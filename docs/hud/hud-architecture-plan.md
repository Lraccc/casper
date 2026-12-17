# CASPER HUD (Face) — Architecture Plan

**Status:** planning document (no application code yet)
**Owner:** `ui-ux-dev` — owns `hud/` and `docs/hud/`
**Depends on:** the Voice plan (`docs/voice/voice-architecture-plan.md`) and the Team Lead's `docs/voice-hud-integration-plan.md` for the shared contract
**Answers:** ARCHITECTURE.md §12 Q2 (how the UI is hosted) and Q11 (a local HTTP API) **for the HUD only**

---

## 1. Scope and non-goals

### 1.1 What the HUD is

The HUD is a **read-mostly view over core state**, plus one narrow write path: the approval answer. It is a browser page served by the CASPER core process from static files. It renders what the core already knows — conversations, tool calls, permission decisions, agent runs, memory, health, provider usage — and it answers permission prompts that the core raises.

The governing rule from ARCHITECTURE.md §3.16 is verbatim:

> "Everything the UI can show about an action is also available in the log — the UI is a view over the same state, not a separate truth."

Every fact the HUD displays therefore has exactly one owner: the core symbol that holds it. The HUD keeps no authoritative copy, no derived ledger, no shadow database.

### 1.2 Non-goals

The HUD does **not**:

| Non-goal | Why it is excluded |
|---|---|
| Duplicate intelligence, memory or orchestration logic | The core already owns routing, agents, tools and memory. A second implementation is a second truth. |
| Bypass, soften or re-implement the permission gate | The gate is the single choke point (ARCHITECTURE.md §6). The HUD answers a question the gate asks; it never decides. |
| Write its own audit trail | Approvals through the HUD produce the *same* `AuditEntry` as terminal approvals. One decision, one audit row. |
| Strip or reinterpret untrusted-content fencing | Tool output stays fenced exactly as it is in the CLI. The HUD renders it; it does not sanitise it into "CASPER said this". |
| Get unrestricted system access | No filesystem, no process spawn, no direct database handle, no tier override. |
| Expose a general-purpose integration API | ARCHITECTURE.md §12 Q11 is answered for the HUD only (§6.6). External-tool integration stays open. |
| Become a second approval channel | Voice is never an approval channel; the terminal is the fallback, not a second prompt (§4). |
| Provide a second place to change behaviour | Settings writes are narrow and go through the core's `UserSettings` (§11.3). |

### 1.3 What "done" means for this document

This plan specifies the HUD's stack, API/event contract, approval-panel contract, surface-to-core mapping, security model, file layout, tests, dependencies, milestones and open questions. It writes no application code. Code lands after the owner answers §11.

---

## 2. Technology choice

### 2.1 Stack

| Layer | Choice | Notes |
|---|---|---|
| Framework | React 18 + TypeScript | Component model matches a streaming chat plus a set of independent panels. |
| Styling | Tailwind CSS | No component library: the UI is a handful of panels, and Tailwind keeps the visual system in one file. |
| Build | Vite | Fast, minimal config, produces a static `dist/`. |
| Runtime | Static files served by the core Python process | No Node server at runtime. |
| Transport | HTTP + Server-Sent Events (SSE) | SSE over WebSocket: one-way server→client push plus ordinary POSTs for writes. |

**Node is build-time only.** The shipped application is `hud/dist/` served by the core process. There is no `npm start`, no Node process, no Next.js server runtime, no separate HUD process to launch. The owner starts **one** process.

### 2.2 How the core finds the built SPA

Assumption (to confirm with the core team): the core resolves the HUD bundle at startup, in this order:

1. `CASPER_HUD_DIR` environment variable, if set.
2. `<repo>/hud/dist` when running from a checkout.
3. `<data_dir>/hud` — a copy installed into the user's data directory for packaged installs.

If none of these resolve, the core starts and runs headless; the HUD is simply absent and the terminal remains the only surface. This must not be a startup failure: the owner has decided the terminal is the fallback, and the fallback must work when the HUD was never built.

The core's HTTP server serves:

- `GET /` and any unmatched non-`/api/` path → `hud/dist/index.html` (SPA fallback), so client-side routing works on reload.
- `/assets/*` → the built static assets, with long-lived cache headers for content-hashed filenames.
- `/api/*` and `/events` → the JSON/SSE API (§3), which is **not** subject to the SPA fallback.

### 2.3 Developer workflow

```
# one-time
cd hud && npm install

# iterate
npm run dev        # Vite dev server on 5173, proxying /api and /events to the core on 127.0.0.1:8765

# build
npm run build      # -> hud/dist/
npm run typecheck  # tsc --noEmit
npm run test       # vitest run
```

The dev server proxies to the running core so the developer gets hot reload against real core state without a second process in the shipped product. In dev mode the core prints its session token; the Vite proxy injects it as a header so the token is never typed into the browser console by hand.

### 2.4 The tradeoff this accepts

Accepted costs:

- **Two toolchains** (Python and Node/TypeScript) in one repository. A pure-native UI (WPF/WinUI) or a server-rendered Python UI would avoid it, at the cost of a much worse streaming/text-rendering experience and weaker test story.
- **A process boundary** between the core and the browser: state is fetched over HTTP rather than passed by reference, so the HUD must handle staleness and reconnection explicitly (§8, §12).

Why it is still right for this project: the HUD is a static SPA with no server state of its own, so the boundary costs one local HTTP hop and buys a real browser, real accessibility tooling, real component tests, and a build pipeline that any web developer can pick up. The alternative (embedding a browser engine in Python, or a TUI) loses all four for a surface whose entire job is to display rich text, streaming deltas and a trust-distinct approval panel.

What it does **not** cost: no runtime Node dependency, no second process, no Docker, no network service.

---

## 3. API and event-stream contract

All endpoints are served by the core on `127.0.0.1` only, require the per-session token (§6.2), and are same-origin from the HUD's page.

### 3.1 Common envelope

Every JSON response:

```json
{ "ok": true, "data": { } }
```

Every error:

```json
{ "ok": false, "error": { "code": "not_found", "message": "conversation 42 does not exist" } }
```

`code` is a stable machine-readable string; `message` is human text safe to render.

### 3.2 Snapshot endpoint — state loaded on connect

`GET /api/snapshot`

Returns everything the HUD needs to render cold, so a reconnecting client is correct without replaying history.

```json
{
  "ok": true,
  "data": {
    "server_time": "2026-12-15T10:31:02Z",
    "health": {
      "core": "up",
      "voice": "up",
      "memory": "degraded",
      "providers": "up"
    },
    "conversation": {
      "active_id": "c-8f21",
      "title": "Roadmap review",
      "messages": [
        { "id": "m-1", "role": "user", "content": "Summarise the roadmap",
          "timestamp": "2026-12-15T10:30:00Z", "request_id": "r-771" },
        { "id": "m-2", "role": "assistant", "content": "Phase 7 is next.",
          "timestamp": "2026-12-15T10:30:03Z", "request_id": "r-771" }
      ]
    },
    "permissions": {
      "pending": [],
      "recent": [
        { "tool": "files.write", "tier": "sensitive", "decision": "approved",
          "agent": "writer", "reason": null,
          "timestamp": "2026-12-15T10:29:41Z" }
      ]
    },
    "agents": {
      "recent_runs": [
        { "request_id": "r-770", "agent": "researcher", "answered_by": "agent",
          "model": "free-model", "seconds": 4.2, "total_tokens": 812 }
      ]
    },
    "memory": {
      "items": [
        { "id": "mem-12", "content": "Owner prefers Windows-first tooling",
          "created": "2026-12-01T08:00:00Z", "score": 0.71 }
      ]
    },
    "voice": { "state": "idle", "available": true },
    "audit_summary": { "approved": 14, "denied": 2, "auto": 31, "timed_out": 1 },
    "settings": {
      "voice": true, "voice_speed": 1.0, "wake_sensitivity": 0.6,
      "default_model": "free-model", "memory_enabled": true,
      "conversation_logging": true
    }
  }
}
```

Core symbols read: `Core.health_report()`, `ConversationManager.active` / `.messages()` / `.list_conversations()`, `AuditLog.entries` / `.summary()`, `RunHistory.tool_calls` / `.decisions` / `.summary()`, `CentralIntelligence.last_info`, `MemoryManager.list_all()`, `UserSettings`, `VoiceSubsystem` state.

### 3.3 Event stream

`GET /events` — `text/event-stream`. Each frame:

```
event: text.delta
id: 41
data: {"type":"text.delta","request_id":"r-771","ts":"2026-12-15T10:30:01Z","data":{"delta":"Phase 7"}}

```

The SSE envelope mirrors the HTTP envelope so one client-side decoder handles both:

```json
{
  "type": "text.delta",
  "request_id": "r-771",
  "ts": "2026-12-15T10:30:01Z",
  "data": { }
}
```

**Every event carries the `request_id` correlation ID** (or `null` for events with no request, e.g. subsystem health). This is ARCHITECTURE.md §9's single correlation ID tying wake event → transcript → context assembly → model call(s) → tool calls → permission decisions → final response, and it is what makes the HUD's request-trace view possible.

Event names — the HUD's own vocabulary, dotted and lowercase, matching the core's existing lowercase decision vocabulary (`auto`/`approved`/`denied`/`timed_out`):

| Event | `data` payload | Source symbol |
|---|---|---|
| `request.started` | `{"source":"text\|voice\|agent","conversation_id":"c-8f21"}` | `Request` (`casper/core/models.py`) |
| `text.delta` | `{"delta":"..."}` | `CentralIntelligence.stream()` yields |
| `request.finished` | `{"model":"...","routing_reason":"...","total_tokens":812,"seconds":4.2,"answered_by":"agent","agent":"researcher"}` | `CentralIntelligence.last_info` (`ExecutionInfo`) |
| `tool.call` | `{"tool":"files.read","tier":"safe","agent":"reader","arguments":{...}}` | `Orchestrator.announce` / `RunHistory.record_call` |
| `tool.refused` | `{"tool":"files.write","reason":"not on <agent>'s allowlist"}` | `Orchestrator.announce` refusals |
| `permission.pending` | `{"prompt_id":"p-91","tool":"files.write","tier":"critical","detail":"C:/projects/casper/secrets.env","arguments":{...}}` | `PermissionGate.check` → `ApprovalPrompt.ask` |
| `permission.decision` | `{"prompt_id":"p-91","tool":"files.write","tier":"critical","decision":"approved","reason":null}` | `PermissionDecision` |
| `subsystem.health` | `{"name":"voice","health":"up"}` | `Core.health_report()` |
| `voice.state` | `{"state":"listening\|thinking\|speaking\|blocked"}` | `VoiceSubsystem` (§5.4) |

The provider event vocabulary (`EventKind`: `TEXT`, `TOOL_CALL`, `USAGE`) is **not** reused verbatim. Reason: that vocabulary is the provider-interface contract (D24 — "three kinds, and only three"), describing what came back from a model provider. The HUD stream is a different concern — core lifecycle and UI updates — with a different audience (the browser) and a different lifecycle (it spans several requests, includes permission and health events the provider never sees). Reusing the provider names would imply a false equivalence and would put UI-only events (permission, health, voice) into a contract frozen at three kinds. The provider kinds map into the HUD stream as `text.delta` / `tool.call` / usage folded into `request.finished`; the provider interface stays exactly three kinds.

### 3.4 Chat / message submission

`POST /api/chat`

```json
{ "text": "Summarise the roadmap", "conversation_id": "c-8f21", "source": "text" }
```

```json
{ "ok": true, "data": { "request_id": "r-771", "conversation_id": "c-8f21" } }
```

The core builds a `Request` (`text`, `request_id`, `source`, `timestamp`, `conversation_id`) and calls `CentralIntelligence.stream(request)`. The HTTP response returns immediately with the `request_id`; the text arrives as `text.delta` events on the stream. The HUD never assembles a response from its own buffer — it renders deltas and the final message comes from `ConversationManager.record_turn` (surfaced in the next snapshot or as a `request.finished` follow-up).

`source` is `text` for HUD-originated messages. Voice submissions originate in the core (the Voice team owns that path) and reach the HUD only as events.

### 3.5 Approval answer

`POST /api/permissions/{prompt_id}/answer`

```json
{ "decision": "approved" }
```

```json
{ "ok": true, "data": { "prompt_id": "p-91", "decision": "approved" } }
```

`decision` is `approved` or `denied` only. There is no field for tier, timeout, preferences, or a deferred answer — by construction, the endpoint cannot express them (§4.4). See §4 for the full contract.

### 3.6 Conversation endpoints

| Method | Path | Reads / writes | Core symbol |
|---|---|---|---|
| `GET` | `/api/conversations` | list | `ConversationManager.list_conversations(limit)` |
| `GET` | `/api/conversations/{id}` | messages | `ConversationManager.messages(id)` / `.history(id)` |
| `POST` | `/api/conversations` | create | `ConversationManager.start(source="text", title="")` |
| `POST` | `/api/conversations/{id}/switch` | switch | `ConversationManager.switch_to(id)` |
| `PATCH` | `/api/conversations/{id}` | rename | `ConversationManager.rename(id, title)` |
| `DELETE` | `/api/conversations/{id}` | delete | `ConversationManager.delete(id)` |
| `POST` | `/api/conversations/{id}/clear` | clear | `ConversationManager.clear(id)` |
| `GET` | `/api/conversations/search?q=` | search | `ConversationManager.search(query, limit)` |
| `GET` | `/api/conversations/export` | export | `ConversationManager.export()` |

`GET /api/conversations/{id}`:

```json
{ "ok": true, "data": { "id": "c-8f21", "title": "Roadmap review",
  "messages": [ { "id": "m-1", "role": "user", "content": "...",
                  "timestamp": "...", "request_id": "r-771" } ] } }
```

### 3.7 Memory endpoints

| Method | Path | Reads / writes | Core symbol |
|---|---|---|---|
| `GET` | `/api/memory` | list all | `MemoryManager.list_all()` |
| `GET` | `/api/memory/search?q=&limit=` | search | `MemoryManager.search(query, limit)` → `ScoredMemory` |
| `GET` | `/api/memory/{id}` | one | `MemoryManager.recall(item_id)` |
| `PATCH` | `/api/memory/{id}` | edit | `MemoryManager.edit(item_id, changes)` |
| `DELETE` | `/api/memory/{id}` | forget | `MemoryManager.forget(item_id)` |

### 3.8 Audit endpoints

| Method | Path | Reads | Core symbol |
|---|---|---|---|
| `GET` | `/api/audit` | entries | `AuditLog.entries` |
| `GET` | `/api/audit?tool=files.write` | filtered | `AuditLog.for_tool(tool)` |
| `GET` | `/api/audit/summary` | counts | `AuditLog.summary()` |

Audit entries are returned in the core's own shape: `{tool, tier, decision, agent, arguments, reason, timestamp}`. Arguments arrive already redacted — `AuditLog.record` passes them through `redact()` (`casper/core/logging.py`). The HUD renders them as-is and does not re-redact or "clean" them.

### 3.9 Health endpoint

`GET /api/health`

```json
{ "ok": true, "data": { "core": "up", "voice": "up", "memory": "up",
                        "providers": "up", "checked_at": "2026-12-15T10:31:00Z" } }
```

Reads `Core.health_report() -> dict[str, str]`, whose values are `Health` enum members (`starting`/`up`/`degraded`/`down`/`stopped`).

### 3.10 Settings endpoint

`GET /api/settings` → the current `UserSettings` fields.
`PATCH /api/settings` → a partial update, applied through the core's settings service.

```json
{ "ok": true, "data": { "voice_speed": 1.1, "default_model": "free-model" } }
```

The endpoint accepts only the known `UserSettings` keys. Unknown keys are rejected with `code: "unknown_setting"` rather than silently ignored, and `UserSettings.save()` must be changed to write the full current field set — see §11.3.

### 3.11 Agent / run trace endpoints

| Method | Path | Reads | Core symbol |
|---|---|---|---|
| `GET` | `/api/runs` | recent runs | `RunHistory.summary()` |
| `GET` | `/api/runs/{request_id}` | one run | `RunHistory.tool_calls` / `.decisions` filtered by `request_id` |
| `GET` | `/api/providers/calls?request_id=` | provider-call projection | **new core projection** (§5.2) — does not exist yet |

### 3.12 Error codes

`not_found`, `bad_request`, `unknown_setting`, `conflict` (e.g. answering an already-answered prompt), `forbidden` (bad or missing token), `unavailable` (core subsystem down), `internal`.

---

## 4. The approval panel contract

This is the highest-risk part of the HUD. It must be exactly as strict as the terminal prompt it replaces.

### 4.1 One question, one prompt

`PermissionGate` takes **one** `ApprovalPrompt` (Protocol: `async ask(tool: str, tier: PermissionTier, detail: str) -> bool`). The core installs a **composite prompt** that routes a single question to exactly one surface:

```
                ┌───────────────────────────┐
 gate.ask() ──► │ CompositeApprovalPrompt   │
                └───────────┬───────────────┘
            HUD attached &   │   HUD absent / unhealthy /
            healthy?        │   stream closed
             yes            │            no
                │           │            │
                ▼           ▼            ▼
        HudApprovalPrompt  ──►  terminal (the existing
        (SSE permission.pending →  `_ConsoleApprovalPrompt`)
         POST answer)
```

**Never both at once.** Two prompts for one decision is two chances to answer the same question, and the last answer would win. The composite asks the HUD only when the HUD is attached and its event stream is open; otherwise it asks the terminal. The decision is recorded once, by the gate, either way.

The composite must be a core-side component (the HUD team does not own `casper/`); see §7.2.

### 4.2 How a prompt reaches the HUD

1. `PermissionGate.check(call, definition, detail=...)` decides the tier requires an ask.
2. It calls `ApprovalPrompt.ask(tool, tier, detail)`.
3. The composite emits `permission.pending` on the event stream with a `prompt_id`, the `tool`, the `tier`, the `detail` string and the (already-redacted) `arguments`.
4. The HUD renders the panel with Approve and Deny buttons, and nothing else actionable.
5. The HUD posts the answer. The composite resolves the pending `ask()` future with `True`/`False`.
6. The gate produces a `PermissionDecision` and records it in the `AuditLog` exactly as it would for a terminal answer.

The composite must never start an ask unless it has exactly one delivery target, and it must resolve every pending ask exactly once.

### 4.3 HUD disconnect mid-prompt = denial

If the event stream closes while a prompt is outstanding — browser tab closed, laptop slept, core shutting down — the composite resolves the outstanding `ask()` with `False`. This is **exactly** the gate's timeout behaviour: a timed-out prompt is a denial, never an approval. A disconnected HUD therefore can never leave a critical action running unattended, and never turns an unanswered question into consent.

The HUD must also handle the reverse case: if the panel's answer POST fails (network error, token expired), the HUD shows the prompt as still pending and does **not** optimistically remove it from the list — the decision is only removed when the `permission.decision` event arrives. Otherwise the HUD's screen and the audit log could disagree.

### 4.4 The critical panel renders `detail` verbatim

`detail` is produced by `ToolDefinition.target_detail: Callable[[dict, Path | None], str]` — the callable that yields the exact target string, e.g. the exact query or the exact path.

**The panel renders `detail` verbatim. It never reconstructs the target from the tool arguments.** Reconstructing the target in the frontend is precisely how a panel ends up describing a different action from the one the gate is about to allow: the arguments can be aliased, defaulted, or partially normalised, and the target string is the one thing the gate itself will act on. The frontend has no way to reproduce that logic faithfully, and a mismatch between "what the panel said" and "what the gate allowed" is a security failure, not a cosmetic bug.

The panel therefore displays, without transformation:

- the `detail` string, character-for-character;
- the `tool` name;
- the `tier` (SAFE / ROUTINE / SENSITIVE / CRITICAL), rendered with a distinct treatment for CRITICAL;
- the redacted `arguments` as supplementary context, clearly marked as context and not as the target.

### 4.5 What the panel may not do

| Forbidden | Reason |
|---|---|
| Auto-approve anything | The gate's decision is the owner's; an auto-approval is an unreviewed action. |
| Infer approval from silence, timeout or page hide | A timeout is a denial by rule. |
| Hold an approval for later ("approve next time") | The gate supports preferences via `set_preference`; the panel may not smuggle a preference in through the answer endpoint. |
| Change the tier, the timeout, or the preferences | The gate owns `PermissionTier`, `timeout_seconds`, and `preferences`. |
| Offer bulk-approve or "approve all of this tier" | For CRITICAL this is auto-approval with extra steps. |
| Show a "remember my choice" toggle | ARCHITECTURE.md §3.17: that option may exist for SENSITIVE, **never for CRITICAL**. If it is offered for SENSITIVE, it must be a separate, explicit action that calls the gate's `set_preference(tool, allowed)` — not a side effect of clicking Approve. |
| Render a tool result as CASPER's own speech | Untrusted content stays fenced (§6.5). |
| Accept voice as an approval | Voice is never an approval channel (§4.8). |

### 4.6 One audit entry, one path

A HUD approval is not a second audit path. The gate calls `AuditLog.record(decision)` once, producing one `AuditEntry` with the tool, tier, decision, agent, arguments, reason and timestamp — indistinguishable in shape and content from a terminal approval. The panel does not write to the audit log, and the HUD's own rendering of "approved" is a view of that same entry, not a separate record.

### 4.7 The panel's timeout behaviour

The gate's `timeout_seconds=60.0` (the `PermissionGate` default) applies unchanged. The HUD displays a countdown for SENSITIVE and CRITICAL prompts so the owner knows the window is closing, but the countdown is advisory — the gate's clock is the only one that counts. On timeout the HUD receives `permission.decision` with `decision: "timed_out"` and shows the prompt as timed out (a denial).

### 4.8 Voice is never an approval channel

Voice output never carries an approval request, and the spoken-text cleaner in the Voice plan must not synthesise one. The voice presence indicator shows `blocked` when a permission prompt is outstanding, so the owner knows a spoken answer will not resolve the prompt. The composite prompt never consults the voice subsystem for an answer.

---

## 5. What the HUD shows and where each fact comes from

### 5.1 Surface → core state mapping

Every HUD surface reads exactly one core owner. If a fact has no owner in this table, it is either a gap (§5.2) or it does not belong in the HUD.

| HUD surface | Core state it reads | Exact existing symbol |
|---|---|---|
| **Chat window** — message list, streaming text | Active conversation's messages; streamed deltas | `ConversationManager.active`, `.messages(id)`, `.history(id)`; `CentralIntelligence.stream(request)` |
| **Chat window** — send | Builds a `Request`, runs a turn | `Request` (`casper/core/models.py`); `CentralIntelligence.respond` / `.stream` |
| **Tool-call activity** — live tool calls, refusals | Live per-call announcements; recorded calls | `Orchestrator.announce` (one line per tool call, plus refusals); `RunHistory.tool_calls`, `.record_call(...)` |
| **Permission panel** — pending prompt | The gate's outstanding ask | `PermissionGate.check(call, definition, detail=...)` → `ApprovalPrompt.ask(tool, tier, detail)`; `ToolDefinition.target_detail` |
| **Permission panel** — exact target text | The target string itself | `ToolDefinition.target_detail` callable, passed as `detail` |
| **Permission panel** — decision outcome | The recorded decision | `PermissionDecision` (`tool`, `tier`, `decision`, `reason`, `timestamp`, `arguments`, `agent`, `allowed`); `Decision` enum (`auto`/`approved`/`denied`/`timed_out`) |
| **Permission history / audit view** | Every decision, filtered by tool | `AuditLog.entries`, `.for_tool(tool)`, `.decisions()`, `.summary()`; `AuditEntry` |
| **Agent monitor** — live/historical runs | Run records and per-run metadata | `RunHistory.summary()`, `.tool_calls`, `.decisions`; `CentralIntelligence.last_info` (`ExecutionInfo`: `agent`, `answered_by`, `model`, `routing_reason`, `classification_reason`, `category`, `is_default_model`, `memories_used`, `estimated_tokens`, `seconds`, `prompt_tokens`, `completion_tokens`, `total_tokens`) |
| **Conversation browser** — list, search, switch, rename, delete, clear, export | Conversation store | `ConversationManager.list_conversations(limit)`, `.search(query, limit)`, `.switch_to(id)`, `.rename(id, title)`, `.delete(id)`, `.clear(id)`, `.export()`, `.start(source, title)`, `.resume`, `.ensure_active(source)` |
| **Memory browser** — see, edit, delete | Memory store | `MemoryManager.list_all()`, `.recall(item_id)`, `.search(query, limit)` → `ScoredMemory`, `.edit(item_id, changes)`, `.update(item_id, **changes)`, `.forget(item_id)`, `.clear()`, `.remember(...)` |
| **Health panel** | Subsystem health | `Core.health_report() -> dict[str, str]`; `Health` enum; `Subsystem` Protocol (`name`, `async start()`, `async stop()`) |
| **Voice presence indicator** | Voice subsystem state | `VoiceSubsystem` (Voice team's class) — the four states are defined in §5.4 |
| **Request trace** — per-`request_id` timeline | Correlation-ID-linked facts | `correlated(cid)` (`casper/core/logging.py`); `RunHistory`; `AuditLog`; `PermissionDecision.request_id` linkage; `ExecutionInfo` |
| **Settings panel** | Owner-facing settings | `UserSettings` (`casper/core/config.py`), `settings.json` |
| **Provider manager / cost** | Provider list, connectivity, per-model price | `SystemConfig.models`, `provider_model`, `provider_base_url`, `provider_credential_name`; **price is not in core today** (§5.2) |

### 5.2 The two facts the core does not hold today

Two HUD surfaces required by ARCHITECTURE.md §3.16 have no core owner yet. Both are **core-side gaps**, owned by the core team, not by the HUD.

#### 5.2.1 The provider-call projection (ROADMAP Phase 7 DoD)

ROADMAP Phase 7's Definition of Done requires: *"The UI shows what a provider call sent, so nothing leaves the machine invisibly."* Today no core symbol holds the assembled outbound provider request — `CentralIntelligence` assembles context internally and the provider interface returns `EventKind.TEXT`/`TOOL_CALL`/`USAGE`. There is no artefact the HUD could read.

Required core addition — a **read-only, redacted projection** of what was sent to the provider for a given `request_id`: the model, the messages (or a content-addressed summary of them), the tool schemas offered, and the token counts.

Requirements on that projection:

- read-only; the HUD cannot cause a provider call through it;
- redacted under a **policy of its own** (§5.3), not the blanket `redact()`;
- correlated by `request_id`, consistent with ARCHITECTURE.md §9;
- retained only as long as the conversation history it belongs to.

#### 5.2.2 Per-model pricing (ROADMAP 7.4)

ROADMAP 7.4 asks for cost per provider. `Usage` (in `casper/providers/events.py`) deliberately carries **no price** — D24 fixed the compatible interface to carry no price per model. So price cannot be derived from usage events; it must be **configuration**.

Required core addition: per-model price entries in the config (`SystemConfig` or a sibling config file), so the HUD can compute `total_tokens → cost` from configuration the owner can edit, not from a hardcoded table in the frontend. The HUD shows the configured rate alongside the computed cost, and labels the cost an estimate.

### 5.3 The redaction subtlety

`redact(value)` in `casper/core/logging.py` does two things:

1. masks registered secret values by string (via `register_secret(secret)`), anywhere they appear;
2. masks **entirely** any dict key named `api_key`, `apikey`, `authorization`, `auth_token`, `content`, `credential`, `password`, `secret`, or `token`.

Rule 2 is correct for the audit log — an audited tool call's `content` field can carry file bodies or web payloads that should not be logged in full. But it is wrong for the provider-call projection: **the key a message body arrives under is exactly `content`**. Applying `redact()` wholesale to the provider request would blank every message, and the provider-call view would show nothing but skeleton structure — precisely defeating the ROADMAP requirement.

The provider-call projection therefore needs its own redaction policy, owned by the core:

| What | Policy |
|---|---|
| Registered secret values (`register_secret`) | Masked by value, via `redact()` — always |
| Credential-bearing keys (`api_key`, `authorization`, `auth_token`, `credential`, `password`, `secret`, `token`) | Masked entirely |
| Message bodies under `content` | **Shown** — the owner's own conversation is what the screen is for |

This policy lives in the **core**, not in the frontend. A frontend that strips or restores redaction is a second policy engine, and the two will eventually disagree about what is safe to show.

Assumption to confirm with the core team: whether the provider-call projection can reuse `redact()` with a key-exclusion list, or needs a sibling function. Either way the policy and its code live in `casper/`.

### 5.4 The voice presence indicator (four states)

ROADMAP 7.2 requires a voice overlay indicator showing what the voice subsystem is doing. The HUD implements it as a four-state machine:

| State | Meaning | Entry condition | Exit condition |
|---|---|---|---|
| `idle` | Mic not active, nothing happening | Start-up, or after speaking/settling | Wake word detected → `listening` |
| `listening` | Mic active, capturing speech | Wake word / open mic | Transcript ready → `thinking`; mic closed → `idle` |
| `thinking` | Transcript submitted, awaiting the model | Transcript submitted to `CentralIntelligence.stream()` | First text delta → `speaking`; barge-in → `listening`; error → `idle` |
| `speaking` | Spoken output in progress | First delta / TTS playback started | Playback finished → `idle`; barge-in → `listening` |
| `blocked` | Something needs the owner, and voice cannot supply it | A permission prompt is pending, or the gate is waiting on a decision | Prompt resolved → previous idle/thinking state |

**Owner of the state machine:** the **Voice team** (its `VoiceSubsystem` inside `casper/voice/`), which is the only component that knows when the mic is open and when playback starts. The HUD does not infer voice state from text deltas or from the presence of a conversation — it renders the `voice.state` event and nothing else. The HUD team defines the four states' *presentation*; the Voice team owns the *transitions*.

The `blocked` state is the HUD's way of making §4.8 visible: when a permission prompt is outstanding, the indicator shows `blocked`, and the owner is directed to the HUD panel or the terminal. A spoken "yes" during `blocked` must do nothing.

---

## 6. Security model

### 6.1 Loopback only

The core's HTTP server binds **`127.0.0.1`** and nothing else. Never `0.0.0.0`: a wildcard bind would expose the owner's conversations, memories and permission panel to the whole network — the local API is the most sensitive surface CASPER has.

The HUD must also refuse to connect to a non-loopback origin, and the core should reject requests whose `Host` header is not a loopback name (defence against DNS-rebinding).

### 6.2 Per-session token

Every request and every SSE connection requires a **per-session token**, generated fresh when the core process starts, printed to the console, and never written to disk in plain text or passed on a command line (ARCHITECTURE.md §6, boundary 5: secrets go to the credential store only).

- Header: `X-Casper-Token: <token>`.
- The token is checked before the request is routed; a missing or wrong token gets `403` with `code: "forbidden"`.
- The token is **not** placed in the URL, so it does not land in browser history or server logs.
- In dev mode, the Vite proxy injects the header server-side (§2.3) so the token is never typed by hand.

**Why a token on loopback is needed:** a malicious page in the owner's own browser can make requests to `http://127.0.0.1:8765`. Same-origin policy stops it from *reading* the responses, but it does not stop it from *sending* them — including a POST to the approval-answer endpoint. A per-session token, which the browser page cannot read (same-origin) and a foreign page cannot know, closes that hole.

### 6.3 Same-origin only, no permissive CORS

- No `Access-Control-Allow-Origin` header is ever emitted for a foreign origin.
- No `Access-Control-Allow-Credentials: true`.
- The API does not accept cookies or bearer tokens from browser storage.
- The SSE stream requires the same token header, so a foreign page cannot subscribe to the conversation stream either.

### 6.4 No direct database access

The HUD never opens `conversations.db` or any other store. It has no filesystem or process access at all — it is static files and HTTP calls. The core serves the data, because a HUD that read the database itself would be a **second reader of the truth**, bypassing the core's read path and, with it, the core's redaction, its concurrency handling and its `Request`/`Message` shaping.

### 6.5 Untrusted content stays fenced

Tool results and web-page bodies shown in the HUD stay fenced exactly as they are in the CLI:

- The core applies `fence(body)` (`casper/core/untrusted.py`), with `UNTRUSTED_START` / `UNTRUSTED_END` / `UNTRUSTED_NOTICE` markers.
- The HUD renders the fenced region in a visually distinct, non-CASPER style (different colour, a "tool output" label), and **does not strip the fence markers** and **does not render a tool result as if it were CASPER's own speech**.
- `neutralise_fence_markers(text)` is applied by the core before any untrusted body is stored or streamed, so a malicious page cannot inject its own fence markers to escape the fenced region in the HUD.
- The HUD's own rendering of a tool result never interprets it. There is no "run this" affordance on tool output.

### 6.6 What the API is, and what it is not

The local HTTP API exists **to serve the owner's own HUD**. It is not a general-purpose integration surface for external tools.

This answers ARCHITECTURE.md §12 **Q11 for the HUD only** ("Whether a local HTTP API is exposed for external tools"): the HUD's answer is "yes, a local HTTP API exists, but it is scoped to the HUD — it is loopback-only, token-gated, same-origin, and its contract is the HUD's contract." Whether CASPER exposes a broader, authenticated integration API for external tools **remains open** and is not settled by this plan.

### 6.7 No execution, no tier override

The HUD has no endpoint that executes a tool, changes a tool's tier, changes a timeout, alters gate preferences behind the owner's back, spawns a process, or touches the filesystem. Its entire write surface is:

1. submit a chat message;
2. answer one permission prompt (approve / deny);
3. conversation and memory management (delete/edit, which the core already exposes to the CLI);
4. settings updates (§3.10).

### 6.8 Audit of the HUD itself

Approvals given in the HUD are audited by the gate (§4.6). The HUD's own read traffic is not separately audited — it reads state the owner owns, through the core, on loopback. Assumption for the owner: if HUD access should itself appear in the audit log, the core team can add a "HUD connected / disconnected" line without changing gate semantics.

---

## 7. Module and file layout under `hud/`

### 7.1 The tree

```
hud/
  package.json
  tsconfig.json
  tsconfig.node.json
  vite.config.ts
  tailwind.config.ts
  postcss.config.js
  index.html
  .env.example              # dev-only: core base URL + how to obtain the token
  src/
    main.tsx                # entry point, mounts <App/>
    App.tsx                 # layout shell: header, panels, route switch
    index.css               # Tailwind entry + theme tokens
    api/
      client.ts             # typed fetch wrapper: token header, envelope unwrap, errors
      types.ts              # TS types mirroring the §3 JSON shapes
      events.ts             # SSE subscriber: parse, dispatch by event type
      hooks.ts              # useSnapshot, useEvent, useStream (reconnect + backfill)
    state/
      store.ts              # tiny client store: snapshot + event-reduced state
      reducer.ts            # pure reducer: (state, event) -> state  (unit-testable)
      selectors.ts          # derived views (permission list, trace timeline)
    components/
      layout/
        AppShell.tsx
        StatusBar.tsx       # health, voice state, correlation id of last request
      chat/
        ChatWindow.tsx
        MessageList.tsx
        MessageItem.tsx     # renders role; unfenced vs fenced content distinctly
        Composer.tsx
      tools/
        ToolActivity.tsx    # live tool calls + refusals
        ToolCallItem.tsx
      permissions/
        PermissionPanel.tsx # the pending prompt list
        PermissionPrompt.tsx# renders detail VERBATIM; Approve/Deny only
        PermissionHistory.tsx
      agents/
        AgentMonitor.tsx
        RunDetail.tsx       # per-request_id trace timeline
      conversations/
        ConversationBrowser.tsx
        ConversationList.tsx
      memory/
        MemoryBrowser.tsx
        MemoryItem.tsx
      health/
        HealthPanel.tsx
      voice/
        VoiceIndicator.tsx  # idle | listening | thinking | speaking | blocked
      provider/
        ProviderCalls.tsx   # provider-call projection view (needs §5.2.1)
        CostTable.tsx       # per-model price view (needs §5.2.2)
      common/
        Fenced.tsx          # renders an unfenced/fenced body correctly
        Button.tsx
        Empty.tsx
        ErrorBanner.tsx
    routes.ts               # hash routing (no server config needed)
  tests/
    reducers.test.ts        # event reducer: pure, fast
    client.test.ts          # api client: envelope, token header, errors
    PermissionPrompt.test.tsx
    VoiceIndicator.test.tsx
    MessageItem.test.tsx    # fenced vs unfenced rendering
    __fixtures__/           # recorded JSON snapshots + event sequences
  src/__tests__/            # vitest colocated tests (if preferred over tests/)
```

### 7.2 What the HUD does **not** own

The HUD owns **no `casper/` code**. The core-side support it needs is built and reviewed separately by the core team, in separately-reviewed commits:

| Core-side component | Needed by | Why it cannot live in the HUD |
|---|---|---|
| Local HTTP server (loopback, token, same-origin) | all endpoints | Must be inside the trusted process; the HUD is untrusted-by-construction |
| Event bus / SSE broadcaster | `/events` | Same |
| `CompositeApprovalPrompt` | §4.1 | It must sit inside the gate's process and own the pending-ask lifecycle |
| `HudApprovalPrompt` | §4.1 | Same |
| Provider-call projection + its redaction policy | §5.2.1, §5.3 | It reads the assembled provider request; the frontend never sees it before it exists |
| Per-model price configuration | §5.2.2 | Config, not UI |
| `UserSettings.save()` writing the full field set | §3.10, §11.3 | Core code; the HUD cannot patch it |

The HUD's contract with these is the JSON shapes in §3 and the Team Lead's integration plan. The HUD team codes against that contract and can build the static shell before any of it exists.

### 7.3 Client state shape

One reducer, one shape, no duplication:

```ts
type HudState = {
  health: Record<string, string>;
  conversation: { activeId: string | null; messages: Message[] };
  pendingPermissions: PendingPermission[];
  permissionHistory: AuditEntry[];
  tools: ToolCallItem[];
  runs: RunSummary[];
  memory: MemoryItem[];
  voice: { state: VoiceState; available: boolean };
  settings: UserSettings;
  connection: "connecting" | "live" | "reconnecting";
  lastRequestId: string | null;
};
```

The reducer is a pure function over `(state, event)`, so the whole event vocabulary can be unit-tested without a browser or a core (§8).

---

## 8. Testing strategy

All tests are mock/fixture driven. **No test hits the network. No test needs a live core.**

### 8.1 HUD-side suites (live under `hud/`, owned by the HUD team)

| Suite | Tool | What it covers |
|---|---|---|
| Reducer tests | Vitest (Node env, no DOM) | Every event type in §3.3 reduces correctly; unknown event types are ignored, not fatal; a reconnect after a gap re-fetches the snapshot rather than assuming continuity |
| API client tests | Vitest + `msw` (or a fetch stub) | Envelope unwrapping, `X-Casper-Token` header on every request, error mapping (`not_found` → 404 branch, `forbidden` → re-auth prompt), no token in URL, query-string encoding for `/api/conversations/search?q=` |
| Component tests | Vitest + React Testing Library | `PermissionPrompt` renders `detail` **verbatim** (assert the exact string, including quotes and paths); Approve/Deny fire exactly one POST each; no third button exists; `VoiceIndicator` renders all five states including `blocked`; `MessageItem` renders fenced content distinctly and does not strip markers |
| Approval-panel behaviour | Vitest + RTL (browser-independent) | Approve → answer posted; Deny → answer posted; **disconnect** → panel returns to pending on reconnect and does not optimistically remove the prompt; **timeout** → `permission.decision` with `timed_out` marks the prompt timed out and disables the buttons |
| Event-stream parsing | Vitest | SSE frame parsing (`event:`/`data:`/`id:`), multi-line `data:`, reconnect with `Last-Event-ID`, malformed frame ignored |
| Type and build checks | `tsc --noEmit`, `vite build` | The contract types in `src/api/types.ts` stay in step with the JSON shapes in §3 |

### 8.2 Contract tests that must live in the core's `tests/`

These need the real core objects, so they live in `C:/projects/casper/tests/` and are written by the core team (or by the core team with the HUD team supplying the fixtures):

| Contract test | Asserts |
|---|---|
| `test_hud_api_contract.py` | The snapshot endpoint returns every key the HUD's `types.ts` declares as required; the JSON types match §3 |
| `test_hud_events.py` | Each event name in §3.3 is emitted with the documented `data` shape; every event carries `request_id` (or `null`); SSE frames are well-formed |
| `test_hud_approval_prompt.py` | The composite asks **exactly one** surface when the HUD is attached and the terminal when it is not — never both; a HUD disconnect mid-prompt resolves the ask with `False` (a denial, matching the timeout rule); the terminal is used when the HUD is unhealthy |
| `test_hud_approval_audit.py` | A HUD approval and a terminal approval produce one `AuditEntry` each, with identical shape and the same tool/tier/agent; no second audit row is created |
| `test_hud_critical_detail.py` | For a critical tool, the `detail` passed to `ask()` is byte-identical to `ToolDefinition.target_detail`'s output; the panel receives that string unmodified |
| `test_hud_security.py` | Requests without the token get `403`; the server is bound to `127.0.0.1` only; no CORS header is emitted for a foreign origin; the SPA fallback does not swallow `/api/*` paths |
| `test_hud_provider_projection.py` | The provider-call projection masks registered secrets by value, masks credential-shaped keys entirely, and **shows** message bodies under `content` |

### 8.3 Fixtures

`hud/tests/__fixtures__/` holds recorded JSON: one full snapshot, one event sequence covering every event type, one permission prompt for each tier, and one fenced tool result. Fixtures are hand-written from the shapes in §3 (not captured from a live run), so the test suite has no dependency on a running core.

### 8.4 What is deliberately not tested in the browser suite

- End-to-end browser automation (Playwright) — skipped for now: it needs a running core, and the house rule is no network-touching tests. The critical behaviours (approval, disconnect, timeout) are covered browser-independently in §8.1 and at the contract level in §8.2. Revisit when a local test core exists.

---

## 9. Dependency analysis with licences

The project rule is "no new dependency without a clear reason". The npm surface is kept to the smallest set that does the job.

### 9.1 Runtime dependencies

| Package | Purpose | Licence | Why it earns its place |
|---|---|---|---|
| `react` | UI runtime | MIT | The framework itself. |
| `react-dom` | DOM renderer | MIT | Required to mount React. |
| `tailwindcss` | Utility CSS | MIT | One styling system for a dozen panels; avoids shipping a component library for two buttons and a list. |
| `zustand` | Small client store | MIT | Holds the reduced state and gives selectors without hand-rolling a store. ~1 kB; the alternative (a reducer + `useSyncExternalStore` by hand) is the same code with more of it ours. |

### 9.2 Development dependencies

| Package | Purpose | Licence | Why it earns its place |
|---|---|---|---|
| `vite` | Dev server + build | MIT | Bundler, dev server with HMR, and the `dist/` output. The one build tool. |
| `@vitejs/plugin-react` | React fast-refresh in Vite | MIT | Required for React HMR. |
| `typescript` | Type checking | Apache-2.0 | The contract types in `src/api/types.ts` are the HUD's main defence against contract drift. |
| `vitest` | Unit/component test runner | MIT | Shares Vite's config and transform pipeline; no second test toolchain. |
| `@testing-library/react` | Component testing | MIT | Tests behaviour the way a user sees it (role, label, text) rather than by implementation detail. |
| `@testing-library/jest-dom` | DOM matchers | MIT | Readable assertions on rendered output. |
| `jsdom` | DOM environment for tests | MIT | Needed to render React components in Vitest. |
| `msw` | Mock the API in tests | MIT | Network mocking at the fetch boundary; keeps tests offline and lets them assert the exact request headers, including the token. |

### 9.3 Deliberately excluded

| Not used | Why |
|---|---|
| A component library (MUI, Ant, Chakra) | The HUD is a handful of panels. A library would add hundreds of kB, its own design language to fight, and a licence review for no gain. Tailwind plus ~10 local components is smaller. |
| A data-fetching library (React Query, SWR) | The HUD has one stream plus a handful of GETs, and needs explicit reconnect semantics that the reducer already defines. A cache library would introduce a second cache — the exact staleness risk §12 warns about. |
| A router library (React Router) | The HUD has a handful of views. Hash routing in ~20 lines is smaller than the dependency. |
| A state library (Redux, Jotai, Zustand-slices) | Covered by `zustand` above. |
| A websocket library | SSE is one-way push and is native in the browser. |
| An SSE client library (`eventsource`) | The native `EventSource` cannot set a custom header, which the token requires. A ~30-line `fetch`-based SSE reader with header support is smaller than adding a dependency — and it keeps the token out of the URL. |
| A markdown renderer | Assistant output must be rendered as text safely. A markdown library is an HTML-injection surface and is not required by any stated need. Decision: plain text with preserved whitespace in v1; revisit if the owner asks for formatting. |
| A charting library | No chart is required by the plan. |

### 9.4 Licence summary

All proposed dependencies are MIT or Apache-2.0 — permissive, no copyleft obligations, no attribution file requirements beyond the standard notices in `node_modules`. The core project remains Python-only at runtime; none of these ship with CASPER, since the shipped artefact is the compiled `dist/`.

---

## 10. Milestones and ROADMAP mapping

### 10.1 ROADMAP Phase 7 mapping

| ROADMAP 7.x | Task | HUD milestone |
|---|---|---|
| 7.1 | Chat window (text conversation, streaming responses) | M2 |
| 7.2 | Voice overlay indicator | M4 |
| 7.3 | Settings surface | M5 |
| 7.4 | Provider manager (add/remove providers, credentials, connectivity, cost) | M6 |
| 7.5 | Agent monitor (live and historical runs, tool calls, approvals, outcomes) | M3 |
| 7.6 | Conversation history (browse, search, export, delete) | M3 |
| 7.7 | Memory browser (see, edit, delete) | M3 |
| 7.8 | Approval panel for SENSITIVE/CRITICAL | M4 |
| 7.9 | Request trace (correlation ID end to end) | M5 |
| 7.10 | Local HTTP API + event stream, core-hosted | M0 (core) → M1 (HUD) |
| 7.11 | Core-hosted static serving of the built SPA | M1 |

### 10.2 Milestone list

| ID | Milestone | What it proves | Depends on |
|---|---|---|---|
| **M0** | **Core support** (core team, separate review): loopback HTTP server with token + same-origin, event bus, `CompositeApprovalPrompt` + `HudApprovalPrompt`, provider-call projection, per-model price config, `UserSettings.save()` full-field write | The core can serve a browser and can ask a browser. **Not a dependency for the HUD's static shell.** | — |
| **M1** | **Static shell**: Vite + React + Tailwind scaffold; `vite build` produces `hud/dist/`; the core serves it and serves the SPA fallback; hash routing; health strip reading `GET /api/health` | The owner starts one process and sees a page. Proves hosting (ROADMAP 7.11) and the HUD's answer to ARCHITECTURE.md §12 Q2. | M0's HTTP server (can start against a stub server for the build) |
| **M2** | **Chat**: snapshot load, message list, `POST /api/chat`, SSE `text.delta` streaming, `request.finished` metadata strip | Text conversation with streaming responses (ROADMAP 7.1), correlated end to end. | M0 event bus + M1 |
| **M3** | **Observability surfaces**: tool activity, agent monitor, conversation browser, memory browser, audit view, request trace | ROADMAP 7.5–7.7. Proves the HUD is a *view over* the core: every fact shown also exists in the log. | M0 API + M2's event client |
| **M4** | **Approval panel + voice indicator**: `permission.pending` → panel, `detail` rendered verbatim, Approve/Deny → `permission.decision`, disconnect = denial, `voice.state` indicator with the five states | ROADMAP 7.2 and 7.8. Proves the composite prompt never double-asks, and that voice never approves. | M0's composite prompt |
| **M5** | **Settings + trace detail**: settings read/patch, per-request trace timeline, full ROADMAP 7.9 view | ROADMAP 7.3 and 7.9. Proves the settings write path does not lose a Voice key (§11.3). | M0's settings service |
| **M6** | **Provider manager + cost**: provider list from `SystemConfig`, connectivity result, per-model price from config, cost estimate from `Usage` | ROADMAP 7.4. Proves price is configuration, not a frontend table. | M0's price config + provider-call projection |

### 10.3 Definition of Done alignment

ROADMAP Phase 7's DoD requires *"The UI shows what a provider call sent, so nothing leaves the machine invisibly."* That is **M6** and depends on the core-side provider-call projection (§5.2.1), which does not exist yet — it is the critical path item for the phase, and it is core work, not HUD work.

The other DoD-relevant properties this plan commits to:

- one process starts CASPER (M1) — no second runtime;
- every UI-visible action is also in the log (§5.1 mapping, §4.6);
- the permission panel is not a second path around the gate (§4);
- untrusted content stays fenced in the UI (§6.5).

### 10.4 Ordering note

M1–M3 are buildable now against the contract in §3, using fixtures. M4–M6 need M0. If M0 slips, the HUD can still ship the shell, chat and observability surfaces with the terminal fallback carrying every approval — the terminal is the fallback for exactly this reason.

---

## 11. Assumptions and open questions for the owner

### 11.1 Known core gaps (core team must build; the HUD cannot)

1. **Provider-call projection.** Nothing in the core records what was sent to the provider. ROADMAP 7's DoD needs it. *Decision needed: does the projection store the full outbound request, or a structured summary (model + messages + tool schemas + token counts)?* Recommendation: the structured summary, redacted under the §5.3 policy, retained with the conversation.
2. **Per-model pricing.** `Usage` deliberately carries no price (D24). Price must be configuration. *Decision needed: where does the price table live — `SystemConfig`, or a separate per-model config file the settings UI can edit?* Recommendation: a separate `pricing` section the owner can edit in the HUD, so the settings surface can own it (ROADMAP 7.4 wants cost per provider).

### 11.2 Per-session token scheme

Assumed: a token generated at core start, printed to the console, required in an `X-Casper-Token` header on every request and on the SSE connection.

Open questions:

- **Delivery to the browser.** How does the owner's browser learn the token? Options: (a) the core prints a URL with the token fragment (`http://127.0.0.1:8765/#t=<token>`, fragment never sent to the server, the SPA reads it and strips it from the address bar); (b) the owner pastes it from the console; (c) the core writes it to a file the dev server reads. Recommendation: (a) fragment for the first-run experience, with (b) as fallback. This is a security decision about how the token lands in the browser — the owner should choose.
- **Expiry.** A token that lives for the life of the process, or one that rotates? Recommendation: per-process, single-use for the initial page load only if the fragment route is used, then held in memory by the SPA (never `localStorage`, which a foreign page on the same origin could not read but a shared-origin XSS could).

### 11.3 The settings-schema question

**This is a live bug risk in the core, not a HUD preference.**

`UserSettings.save()` currently writes a **hardcoded payload**, and `UserSettings.from_dict()` **rejects unknown keys**. Therefore: if the HUD adds or the Voice team adds a new setting, any subsequent write through `save()` will **silently drop** that key from `settings.json` — a Voice key could vanish the first time the owner changes a setting in the HUD.

Required core fix (not HUD-owned): `save()` must write the **current field set** rather than a hardcoded literal, and `from_dict()` should tolerate unknown keys (ignore them, keep them, or error loudly — but not silently discard a key the owner set).

The HUD's `PATCH /api/settings` must validate against the known `UserSettings` field set and reject unknown keys with `code: "unknown_setting"` rather than writing them, so a HUD bug cannot corrupt the file either.

### 11.4 Assumptions this plan made

| # | Assumption | If wrong |
|---|---|---|
| A1 | The core resolves the HUD bundle at `CASPER_HUD_DIR` → `<repo>/hud/dist` → `<data_dir>/hud` | Change the resolution order in the core; the HUD side is unaffected |
| A2 | The core's HTTP server serves the SPA and the API from the same origin and port | The HUD needs an absolute API base URL and CORS would have to be opened — **which §6.3 forbids**. A cross-origin HUD would need a same-origin proxy (Vite's dev proxy does this already), which is the more likely fix. |
| A3 | SSE is acceptable for the event stream (one-way server→client) | A WebSocket would need a new dependency and a different client; the reducer shape stays the same |
| A4 | The core's `Request.request_id` is the correlation ID carried by every event | If the core uses a different field, the event envelope changes, but not the design |
| A5 | `VoiceSubsystem` exposes a four-state value the core can publish as `voice.state` | The Voice team may need to add a small state accessor; the HUD renders whatever four/five values the contract defines (§5.4) |
| A6 | The HUD runs in the owner's normal browser, not an embedded webview | A webview changes distribution, not the contract |
| A7 | Hash routing, so no server rewrite rules beyond the SPA fallback | Path routing would need the same fallback to work for sub-paths — already specified |

### 11.5 Questions for the owner

1. **Token delivery** — fragment URL, console paste, or file? (§11.2)
2. **Pricing location** — `SystemConfig` or an owner-editable settings section? (§11.1)
3. **Provider-call projection scope** — full request or structured summary? (§11.1)
4. **Settings unknown-key policy** — ignore, preserve, or reject in `UserSettings.from_dict()`? (§11.3)
5. **HUD default surface on open** — chat, or the last view? Recommendation: chat, with the permission panel always visible above it whenever a prompt is pending.
6. **Markdown rendering** — plain text in v1 (recommended, §9.3), or a sanitised markdown renderer later?
7. **Cost display precision** — show estimated cost per request, per conversation, and per day?

---

## 12. Risks

| # | Risk | Impact | Mitigation |
|---|---|---|---|
| R1 | **The HUD drifts into a second source of truth** — it caches derived state, keeps its own ledger of approvals, or recomputes decisions the gate already made | The UI and the log disagree; the owner is shown a permission state that is not the real one | One reducer over core-owned events (§7.3); every surface maps to one core symbol (§5.1); no write path other than the API; a `request.finished`/`permission.decision` event is the only way HUD state changes |
| R2 | **The Node toolchain becomes a runtime dependency by accident** — a dev server is shipped, `npm start` creeps into the run path, or the bundle is built at launch | Two processes to start; the owner's "one process" decision is broken; a missing Node install breaks CASPER entirely | `hud/dist/` is a build artefact, not a source; the core serves static files only and never shells out to Node; the shipped release contains no `package.json` requirement; CI builds `dist/` ahead of packaging |
| R3 | **The local API is reached from another origin** — a malicious or compromised page in the owner's browser posts to `127.0.0.1:8765` and drives the approval panel | An unauthorised action is approved by the owner's own local service | Loopback-only bind; per-session token in a header; no CORS headers for foreign origins; `Host` header check against DNS rebinding; no token in URLs (§6.1–6.3) |
| R4 | **The HUD shows stale state because it caches instead of re-reading** — a reconnect assumes continuity and misses events during the gap | The HUD shows an old conversation, or a permission prompt that is no longer pending | On every SSE (re)connect, re-fetch the snapshot and reset state; the snapshot is authoritative, events are deltas; the reducer treats an unknown event type as ignorable rather than as a gap; every pending prompt is resolved by a `permission.decision` event, never by the HUD's own assumption |
| R5 | **The provider-call projection leaks a secret through the trace view** — an API key, bearer token or credential ends up in the outbound request body and is rendered | A secret lands in the browser, in the DOM, and possibly in a screenshot | The projection is built and redacted **in the core**, with a policy of its own (§5.3): registered secrets masked by value, credential-shaped keys masked entirely; the frontend never sees an unredacted projection; the projection is read-only and cannot be echoed back into a request |
| R6 | **The approval panel describes a different action from the one the gate allows** — the frontend reconstructs the target from arguments | The owner approves "delete temp file" while the gate allows "delete C:/Users/carlj/Documents/contracts" | The panel renders `detail` **verbatim** from `ToolDefinition.target_detail`; no reconstruction anywhere in the frontend; a contract test asserts byte-identical passthrough (§4.4, §8.2) |
| R7 | **Two prompts for one decision** — the HUD and the terminal are asked simultaneously | The last answer wins; the owner answered one question and a different action proceeds | The composite prompt asks exactly one surface, chosen by HUD attachment and health; a contract test asserts exclusivity (§4.1, §8.2) |
| R8 | **A disconnect is treated as consent** — the HUD is closed and the pending prompt is abandoned | An unattended critical action runs | A disconnect resolves the ask as `False`, exactly like the gate's timeout; a timeout is a denial by rule (§4.3) |
| R9 | **Voice becomes an approval channel** — a spoken "yes" is honoured, or the spoken-text cleaner passes through a confirmation | An action is approved without the owner's eyes on the target | Voice is never asked; `voice.state` shows `blocked` while a prompt is outstanding; the composite prompt never consults the voice subsystem (§4.8) |
| R10 | **A settings write drops another team's key** — `UserSettings.save()` writes a hardcoded payload | The owner's voice setting silently resets | `save()` writes the current field set; `from_dict()` stops discarding unknown keys; the HUD rejects unknown keys on `PATCH` (§11.3) |
| R11 | **Fence markers are stripped or rendered as CASPER's speech** in the HUD | Untrusted web/tool content is presented as trusted | The core fences and neutralises markers; the HUD renders fenced regions distinctly and never strips markers; no "run this" affordance on tool output (§6.5) |
| R12 | **The HUD's scope grows into the core's** — a feature "just needs" a little core logic, added in a HUD branch | Folder ownership breaks; the core changes without separate review | The HUD owns zero `casper/` files; core support is a separately-reviewed core-team commit (§7.2) |

---

## Appendix — Symbol quick reference

| Symbol | Path |
|---|---|
| `Request`, `Response`, `Message`, `Role`, `ToolCall`, `ToolResult`, `MemoryItem`, `PermissionDecision`, `PermissionTier`, `Decision`, `Source` | `casper/core/models.py` |
| `correlated`, `redact`, `register_secret`, `JsonFormatter`, `configure_logging`, `close_handlers` | `casper/core/logging.py` |
| `Core`, `Subsystem`, `Health` | `casper/core/lifecycle.py` |
| `SystemConfig`, `UserSettings` | `casper/core/config.py` |
| `fence`, `UNTRUSTED_START`, `UNTRUSTED_END`, `UNTRUSTED_NOTICE`, `neutralise_fence_markers` | `casper/core/untrusted.py` |
| `PermissionGate`, `ApprovalPrompt` | `casper/permissions/gate.py` |
| `AuditLog`, `AuditEntry` | `casper/permissions/audit.py` |
| `ToolDefinition` (`name`, `description`, `parameters`, `tier`, `scope`, `handler`, `target_detail`) | `casper/tools/definition.py` |
| `CentralIntelligence`, `IntelligenceResponse`, `ExecutionInfo` | `casper/intelligence/central.py` |
| `Orchestrator` | `casper/orchestration/orchestrator.py` |
| `RunHistory`, `ToolCallRecord` | `casper/orchestration/history.py` |
| `ConversationManager` | `casper/conversations/manager.py` |
| `MemoryManager`, `ScoredMemory` | `casper/memory/service.py` |
| `EventKind`, `Usage` | `casper/providers/events.py` |
| `_ConsoleApprovalPrompt`, `run()` | `casper/cli.py` |
| `VoiceSubsystem` | `casper/voice/` (Voice team) |

