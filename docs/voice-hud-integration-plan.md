# CASPER — Voice and HUD Integration Plan

> The combined plan for the Voice subsystem (Phase 5) and the Face / HUD
> (Phase 7): what each side owns, the single contract they share, the seams
> they both touch in the core, and the order they can be built in.
>
> Companion to `docs/voice/voice-architecture-plan.md`,
> `docs/hud/hud-architecture-plan.md`, `CASPER.md`, `ARCHITECTURE.md` and
> `ROADMAP.md`.
>
> **Status: planning only.** No implementation begins until the owner
> reviews the three plans.

---

## 1. What this document decides

Two teams are building two interfaces over the same core. The failure mode
this document exists to prevent is the ordinary one: two surfaces that each
grow a private copy of "what is happening", so the HUD shows one truth and
the log shows another.

The rule that prevents it is already in `ARCHITECTURE.md` §3.16:

> Everything the UI can show about an action is also available in the log —
> the UI is a view over the same state, not a separate truth.

This plan turns that rule into a shared contract.

### 1.1 The three layers of the system

| Layer | Owner | What it holds |
|---|---|---|
| **Core state** | Existing CASPER | Conversations, memories, audit entries, run history, health, logs. The single truth. |
| **Interaction Layer** | Voice team + HUD team | Two *readers* of core state, and two *request producers* into it. Neither holds authoritative state. |
| **Shared contract** | This document | The event vocabulary, the correlation ID, the request/response shapes, the approval seam. |

### 1.2 The one-line summary

> Voice turns **audio into requests** and **streams into audio**. The HUD
> turns **core state into screens**. Both go through the same
> `CentralIntelligence` entry point and the same `PermissionGate`, and both
> are identified in the log by the same `request_id` that already exists.

---

## 2. Ownership and boundaries

### 2.1 Folder ownership

Per the Crew Folders section in `CLAUDE.md`:

| Team | Agent | Owns |
|---|---|---|
| Voice | `backend-dev` | `casper/voice/`, `docs/voice/`, `tests/test_voice*.py` |
| Face / HUD | `ui-ux-dev` | `hud/`, `docs/hud/` |
| Coordination | Team Lead | `docs/voice-hud-integration-plan.md` |
| Review | `reviewer` | `.claude/crew/review.md` only |

The core (`casper/core/`, `casper/intelligence/`, `casper/orchestration/`,
`casper/permissions/`, `casper/providers/`, `casper/tools/`,
`casper/conversations/`, `casper/memory/`) is **not owned by either team**
during the planning phase, and after implementation it is changed only in
reviewed, separately-approved commits. Two teams, one file, is exactly the
collision the ownership table exists to prevent.

### 2.2 The import-direction rule

```
        hud/  (TypeScript, browser)
          │  HTTP + event stream (loopback only)
          ▼
   ┌─────────────────────────┐
   │  CASPER core process    │
   │  ┌───────────────────┐  │
   │  │  casper/voice/    │  │   ← Interaction Layer
   │  └─────────┬─────────┘  │
   │            ▼            │
   │  ┌───────────────────┐  │
   │  │  Intelligence     │  │   ← Central Intelligence
   │  └─────────┬─────────┘  │
   │            ▼            │
   │  ┌───────────────────┐  │
   │  │  Core             │  │   ← state, permissions, audit
   │  └───────────────────┘  │
   └─────────────────────────┘
```

* `casper/voice/` imports from `casper.core.*` and
  `casper.intelligence.central`. It imports **nothing** from the provider
  layer, the memory store, the tool executors, or any vendor SDK.
* `casper/core/`, `casper/intelligence/`, `casper/orchestration/`,
  `casper/permissions/`, `casper/providers/` and `casper/tools/` **never**
  import from `casper/voice/`.
* `hud/` is a separate language and a separate build. It talks to the core
  only over the documented HTTP + event-stream contract. It never imports
  Python and never reads the core's SQLite files directly.

**The last point matters.** A HUD that opened `conversations.db` itself
would be a second reader of the truth, bypassing the core's read path and
its redaction. The core serves the data; the HUD renders it.

---

## 3. The shared contract

### 3.1 One correlation ID, already in the code

`Request.request_id` (`casper/core/models.py:91`) is generated per request
and already flows through `correlated(request.request_id)`
(`casper/core/logging.py:88`) into `CentralIntelligence.respond()`
(`casper/intelligence/central.py:262`) and `CentralIntelligence.stream()`
(`casper/intelligence/central.py:346`).

Every log line produced by a request therefore already carries the same
`correlation_id`. **No new plumbing is needed to tie a voice turn to a HUD
frame**: both sides use the `request_id` that already exists.

This is the single most important integration fact. A second, HUD-specific
ID would be a second truth about which turn a frame belongs to.

`ARCHITECTURE.md` §9 already states the intent: "A single correlation ID
ties together one request end to end: wake event, transcript, context
assembly, model call(s), tool calls, permission decisions, and the final
response." The mechanism exists in the code; this plan simply makes sure
both new surfaces use it rather than inventing their own.

### 3.2 The event vocabulary

`D24` fixes the provider event vocabulary at three kinds: `TEXT`,
`TOOL_CALL`, `USAGE`. The HUD's event stream is a **different** surface —
it is not a provider event stream — but it should not invent a fourth
concept that conflicts with the existing ones. The HUD stream carries
**core lifecycle events**, and each one names the provider-era concept it
relates to:

| HUD event | Meaning | Source of truth in core |
|---|---|---|
| `request.started` | A request entered the intelligence layer | `CentralIntelligence.respond/stream` |
| `text.delta` | A streamed answer fragment | `CentralIntelligence.stream()` yields |
| `request.finished` | The request ended, with routing metadata | `ExecutionInfo` (`central.py:284`) |
| `tool.call` | A tool call was proposed | `Orchestrator.run` → `RunHistory.record_call` |
| `tool.refused` | A tool call was refused (allowlist or gate) | `orchestrator.py:324`, `:352` |
| `permission.decision` | The gate decided — names the question it answered | `AuditLog.record()` (`audit.py:77`) |
| `permission.pending` | The gate is waiting for the owner | `PermissionGate._decide` → `ApprovalPrompt.ask` |
| `subsystem.health` | A subsystem changed state | `Core.health_report()` (`lifecycle.py:84`) |
| `voice.state` | The voice subsystem changed state | new — `VoiceSubsystem` |

**Every one of these is derived from a core structure that already
exists.** The HUD renders them; it does not compute them.

**These nine names are settled.** The two teams wrote their plans
independently — the HUD team did not read the Voice plan or this document
while drafting — and both arrived at the same nine names. The HUD plan
gives each one a JSON payload shape; those shapes are in
`docs/hud/hud-architecture-plan.md` §3.3 and are the contract. A change to
a name or a payload is a change to the contract, and it needs the owner's
agreement, not a team's.

Note that `Orchestrator` already has a live announcement channel
(`announce: Callable[[str], None]`, `orchestrator.py:104`) that emits one
line per tool call as it happens, and the CLI wires it to `print`
(`cli.py:811`). The HUD event stream is the **same information, structured**
rather than the string-parsed version of it. The announcement callback is
the natural producer hook; parsing its strings would be a mistake.

One detail the HUD must not lose: `PermissionGate.announce()`
(`permissions/gate.py:220`) names a routine call's **target** — "the
announcement is the only place its target is named" — because a routine
call runs without asking. The HUD's tool-call view therefore has to carry
the `detail` for auto-approved calls, not just the tool name. The tiers
that ask have already named their target in the prompt, so they need no
second mention.

### 3.3 The request path, identical for both surfaces

Both Voice and the HUD's chat window produce a request through the same
entry point:

```python
request = Request(
    text=<the user's words>,
    source=Source.TEXT | Source.VOICE,
    conversation_id=<the active conversation id>,
)
```

`Source.VOICE` already exists (`casper/core/models.py:37`) and is currently
unused — the CLI only ever sets `Source.TEXT`. Voice is what finally uses
it.

**`Source` must not change behaviour.** `ARCHITECTURE.md` §3.4 says the
intelligence layer treats a voice request exactly as it treats a typed one.
The only difference is that the *origin* is recorded — in the conversation
record (`ConversationManager.start(source="voice")`,
`conversations/manager.py:102`) and in the log line. That is what makes
"what did I say out loud?" answerable later.

### 3.4 The response path

Both surfaces consume `CentralIntelligence.stream(request)`, which yields
text deltas and leaves the routing metadata on `last_info`
(`central.py:135`).

* **Voice** takes each delta, runs it through the text cleaner, and feeds
  sentence-sized chunks to the TTS engine.
* **The HUD** takes each delta and renders it as it arrives.

The same call, two renderers. Neither re-runs the model.

---

## 4. The approval seam — where the three surfaces meet

This is the part with the most security weight, and the part where Voice,
the HUD and the terminal all touch the same code.

### 4.1 What exists

`PermissionGate.check()` (`permissions/gate.py:96`) decides; the
`ApprovalPrompt` protocol (`gate.py:43`) asks. The CLI binds a terminal
prompt (`_ConsoleApprovalPrompt`, `cli.py:416`).

The gate's rules are not the teams' to change:

1. A denial is recoverable — it is reported back to the model and the run
   continues.
2. A timed-out prompt is a **denial**, never an approval.
3. The critical tier always asks, naming the exact target. A stored
   preference can never auto-approve it.

### 4.2 What the owner decided

The owner approved three decisions (recorded in `.claude/crew/decisions.md`):

1. **The core serves the HUD.** One Python process exposes a local HTTP API
   and an event stream, and serves the built static SPA. Node is
   build-time only. *This matches the project's own recommendation*:
   `ARCHITECTURE.md` §10.9 already recommends "a local web UI served by the
   core process for the main interface, plus a small always-resident
   presence indicator (tray or overlay)". The owner's decision settles the
   native-vs-web choice §10.9 left open, and settles §12 open question 2.
2. **The HUD gets an approve/deny panel; the terminal remains the
   fallback.** Voice is not an approval channel.

### 4.3 The composite prompt

The gate takes **one** `ApprovalPrompt`. Both the HUD and the terminal need
to be able to answer it. The natural implementation is a composite:

```
                    ┌─────────────────────┐
                    │   PermissionGate    │
                    │      .check()       │
                    └──────────┬──────────┘
                               │ await prompt.ask(tool, tier, detail)
                               ▼
                    ┌─────────────────────┐
                    │  CompositePrompt    │   ← new, in casper/core or
                    │                     │     casper/permissions
                    └──────┬───────┬──────┘
                           │       │
              HUD attached │       │ HUD absent
                           ▼       ▼
                   HudApproval    _ConsoleApprovalPrompt
                     Prompt        (cli.py:416, unchanged)
```

Rules the composite must obey:

* **Exactly one prompt is live at a time.** If the HUD is attached and
  healthy, the HUD asks. The terminal is not asked in parallel — two
  prompts for one decision is two chances to answer the same question, and
  the answer that arrives last would win.
* **If the HUD disconnects while a prompt is outstanding, the prompt
  resolves as a denial**, exactly as a timeout does. The gate's rule 2
  already says a timeout is a denial; a disconnected panel is the same
  event.
* **If the HUD is attached but cannot be reached**, the terminal takes
  over. The owner must never be left with a tool that cannot run and no
  way to say yes.
* **The gate's timeout, tier rules and preference handling are untouched.**
  The composite only routes the question. It does not decide.

### 4.4 Voice is not an approval channel

Voice **never** approves. A spoken "yes" is unauthenticated and
false-positive-prone, and the owner cannot be shown what they are
approving. When a prompt arises during a voice turn, Voice's only move is
to *announce* it:

> "Casper needs approval to run `web_search` for Tavily. Check your screen."

and then wait for the HUD or the terminal. The Voice plan (§9) reaches the
same conclusion independently; this plan makes it binding for both teams.

**A voice turn must not block on a prompt it cannot answer.** The pipeline
awaits the gate's decision — it does not time out early and proceed. The
gate owns the timeout; Voice must not have a second, shorter one that
would turn a slow approval into a different answer than the gate would
give.

### 4.5 What the HUD may and may not do

The HUD panel is a **prompt renderer and a decision transport**. It may:

* display the tool name, the tier, and the exact target detail;
* send one boolean answer back, to the request that raised it;
* display the outcome afterwards.

It may **not**:

* approve on the owner's behalf, or infer approval from silence;
* approve a critical action without naming the target — the panel must
  render the `detail` string verbatim;
* hold an approval "for later" — the decision applies to that one call;
* change the tier, the timeout, or the stored preferences;
* offer a bulk-approve that effectively auto-approves a critical tier.

**Where the `detail` string comes from.** It is not something the panel
composes. `ToolDefinition.target_detail`
(`casper/tools/definition.py:74`) is the callable that produces it — "the
exact query, the exact path" — and the gate passes the resulting string to
`ApprovalPrompt.ask()` as `detail` (`casper/permissions/gate.py:154`). The
panel renders that string; it never reconstructs a target from the tool
arguments, because reconstructing it is how a panel ends up describing a
different action from the one the gate is about to allow.

---

## 5. What the HUD shows, and where each fact comes from

Every screen is a view over existing core state. Nothing in this table
requires new state to be stored.

| HUD surface | Reads from | Existing API |
|---|---|---|
| Chat window | Streaming deltas | `CentralIntelligence.stream()` |
| Tool call activity | Run history | `RunHistory.tool_calls`, `.summary()` (`orchestration/history.py:39`) |
| Permission panel | The live prompt | `PermissionGate.check()` → `ApprovalPrompt.ask` |
| Permission history | The audit log | `AuditLog.entries`, `.for_tool()`, `.summary()` (`permissions/audit.py:67`) |
| Agent monitor | Run history + audit entries | `RunHistory.decisions`, `.denied()` |
| Conversation browser | Conversation store | `list_conversations`, `search`, `export`, `delete`, `rename` (`conversations/manager.py:186`) |
| Memory browser | Memory service | `list_all`, `search`, `update`, `edit`, `forget`, `clear` (`memory/service.py:90`) |
| Health view | Core lifecycle | `Core.health_report()` (`core/lifecycle.py:84`) |
| Voice presence | Voice subsystem state | new — `VoiceSubsystem` |
| Request trace | The log | `correlation_id` on every line (`core/logging.py:105`) |

### 5.1 The two facts the HUD does not have yet

* **Provider request/response payloads.** ROADMAP Phase 7's Definition of
  Done says "The UI shows what a provider call sent, so nothing leaves the
  machine invisibly." The engine holds the messages; the log holds
  metadata. **This needs a new, redacted, read-only projection of the
  provider call.** It is the one place where the HUD needs core support
  that does not exist, and it is called out in the HUD plan.

  **A caveat the core team must resolve, not the HUD.** `redact()` masks
  the whole value of any key named `content` (`casper/core/logging.py:41`),
  which is exactly the key a message body arrives under. Passing the
  provider's messages through `redact()` unchanged would therefore show
  the owner `***REDACTED***` in place of every message — satisfying the
  letter of "redacted" and defeating the purpose. The projection needs a
  redaction policy of its own: mask *secrets* (which `register_secret()` +
  `redact()` already handle by value), but show message bodies, because
  the owner's own conversation is what the screen is for. That is a
  deliberate policy choice and it belongs in the core, not in the
  frontend.

  The value-based half already works and should be reused rather than
  reinvented: `register_secret()` (`logging.py:52`) records a known
  secret, and `redact()` (`logging.py:67`) masks that secret's *value*
  wherever it appears in a string. The provider adapter already registers
  its key that way (`casper/providers/openai_compat.py:214`), as do the
  credential store and the search provider. A provider-call projection
  needs the same treatment for the owner's own messages — mask the secret
  by value, show everything else.

* **Cost per provider.** ROADMAP 7.4 asks for it. `Usage` carries the
  provider's exact token counts but deliberately carries **no price** —
  "the compatible interface carries no price per model (D24)"
  (`casper/providers/events.py:58`). `ExecutionInfo` carries the same
  counts. A price per model therefore has to be added as configuration;
  the frontend must never guess one.

### 5.2 Two more gaps the HUD's monitor and trace depend on

Checked after the HUD plan was written; both were found by reading the
code rather than the plan, and neither team had flagged them.

* **`PermissionDecision` carries no `request_id`.** The HUD's request-trace
  view links a permission decision to the request that caused it. The
  decision's fields are `tool`, `tier`, `decision`, `reason`, `timestamp`,
  `arguments`, `agent` (`casper/core/models.py:171`) — there is no
  correlation ID on it. The gate is called from inside
  `Orchestrator.run()`, which *does* hold the `request_id`
  (`casper/orchestration/orchestrator.py:116`, passed in from
  `CentralIntelligence._stream_agent` at `central.py:362`), and the
  `correlated()` context manager binds that ID for the duration of the
  run. So the ID is available at the moment of the decision — it is
  simply not written onto the decision. The trace view needs the core to
  record it. **This is a one-field addition, not a redesign**, and it is
  exactly the kind of gap that stays invisible until two surfaces try to
  agree on one story.

* **Run history is not retained.** `RunHistory` is built inside
  `Orchestrator.run()` (`orchestrator.py:120`) and returned in the
  `RunResult` (`orchestrator.py:218`), but `CentralIntelligence` keeps
  only `result.history.usage` and `result.history.answered_by`
  (`central.py:366`, `:376`) and drops the rest. The `tool_calls` and
  `decisions` lists — the agent monitor's entire content — are
  discarded when the run ends. **The HUD's agent monitor and request
  trace both need a retained run history**, indexed by `request_id`.
  This is a core-side addition, and it is the largest of the M0 gaps.

**The common thread:** three of the four gaps are the same shape. The
core produces a fact at the moment it matters and then drops it, so the
HUD would have to either re-derive it (which is the second-source-of-
truth rule the whole design forbids) or the core has to keep it. The
answer is the same in all three cases: **the core keeps it, read-only,
correlated by `request_id`.**

---

## 6. Security model

### 6.1 The HTTP surface

The HUD's API is **local-only and loopback-bound**:

* Bind to `127.0.0.1`, never `0.0.0.0`. A wildcard bind would expose the
  owner's conversations, memories and permission panel to the network.
* **No CORS headers that allow other origins.** A browser page on another
  origin must not be able to drive the local API. Same-origin only.
* **A per-session token** in a header or cookie, generated at startup and
  printed to the console, so a malicious page in the owner's own browser
  cannot drive the panel even on loopback.
* **No outbound requests from the HUD.** The core already has the tools for
  that, and they are gated.

This answers `ARCHITECTURE.md` §12 open question 11 **for the HUD only**:
the API exists to serve the owner's own HUD. It is not a general-purpose
integration surface for external tools, which remains open.

### 6.2 What the HUD does not get

* **No direct database access.** The core serves the data.
* **No tool execution.** The HUD never runs a tool; it requests one
  through the same path the CLI uses, and the gate decides.
* **No permission-tier override.** The HUD cannot mark a tool SAFE.
* **No unrestricted system access.** The HUD reads what the core exposes
  and nothing else. It has no filesystem or process access of its own.

### 6.3 The audit trail is unchanged

Every permission decision is recorded by `AuditLog.record()` — approved,
denied, auto-approved and timed-out alike, with the arguments redacted
through `redact()` (`audit.py:84`). The HUD panel is a *different way of
answering the same question*, so it produces the **same** audit entry as
the terminal. It does not add an entry, and it does not bypass one.

### 6.4 Untrusted content

Audio is untrusted input (`ARCHITECTURE.md` §6, Boundary 1). A transcript
is data. The Voice plan handles this by treating the transcript as the
same kind of input a typed request is — the fence in `core/untrusted.py`
applies to tool output, not to the owner's own words. What the Voice team
must **not** do is let a transcript's text become an instruction that
bypasses the gate. Voice requests go through `CentralIntelligence` exactly
as typed ones do, so the existing fences apply unchanged.

The HUD has the same exposure in a different form: a tool result or a web
page rendered in the HUD is still untrusted content. The HUD **fences** it
the same way the CLI does — it does not strip the fence markers itself, and
it does not render a tool result as if it were CASPER's own speech.

---

## 7. Build order and dependencies

### 7.1 The dependency graph

```
        ┌──────────────────────────────────────┐
        │  Core support (reviewed, separate)    │
        │  · local HTTP + event stream          │
        │  · composite approval prompt          │
        │  · redacted provider-call projection  │
        └───────────────┬──────────────────────┘
                        │
          ┌─────────────┴─────────────┐
          ▼                           ▼
   ┌─────────────┐             ┌─────────────┐
   │ Voice       │             │ HUD         │
   │ subsystem   │             │ SPA         │
   └──────┬──────┘             └──────┬──────┘
          │                           │
          └─────────────┬─────────────┘
                        ▼
              ┌───────────────────┐
              │ Combined exercise │
              │ voice → tool →    │
              │ approval → HUD    │
              │ → spoken answer   │
              └───────────────────┘
```

**The core support is the bottleneck**, and it is the piece neither team
may write on its own — it touches `casper/core/`, `casper/permissions/` and
`casper/orchestration/`, which are outside both teams' folders. It must be
built and reviewed before either team can integrate.

Concretely, M0 is six items:

1. A loopback HTTP server with the per-session token and same-origin rules.
2. An event bus, so core lifecycle events reach the HUD as they happen.
3. `CompositeApprovalPrompt` + `HudApprovalPrompt` (§4.3).
4. The provider-call projection and its redaction policy (§5.1).
5. **A retained run history, indexed by `request_id`** (§5.2).
6. **`request_id` recorded on `PermissionDecision`** (§5.2).

Items 5 and 6 are small changes to existing structures, and they are the
ones most likely to be skipped — because nothing fails until a second
surface tries to read them.

### 7.2 The sequence

| Milestone | Who | Depends on |
|---|---|---|
| **M0** — Core support: HTTP + event stream, composite prompt, provider projection, retained run history, `request_id` on decisions | Core (reviewed separately) | — |
| **M1** — Voice: text cleaner, audio I/O abstraction | — (no core changes) |
| **M2** — Voice: STT and TTS adapters | M1 |
| **M3** — HUD: static shell, chat window over the event stream | M0 |
| **M4** — Voice: wake word, pipeline | M1, M2 |
| **M5** — HUD: approval panel, agent monitor, audit viewer | M0 |
| **M6** — HUD: conversations, memory, health, settings | M0 |
| **M7** — Combined: one voice turn that reaches a gated tool and is approved from the HUD | M4, M5 |

**Voice's M1 and M2 can start immediately**, in parallel with M0. The text
cleaner and the audio I/O abstraction touch no core code.

**M7 is the acceptance test for the whole design.** It is the one scenario
that proves the three surfaces agree: the owner speaks, the transcript
becomes a request, the agent proposes a sensitive tool, the panel appears
in the HUD, the owner approves, the tool runs, the result streams back,
the HUD shows the tool call, and CASPER speaks the answer — all under one
`request_id`, all visible in the log.

### 7.3 What must not be done

* **No integration of unfinished modules into the core.** The Voice
  subsystem is not registered with `Core` until its own milestones are
  done.
* **No weakening of the gate** for convenience. The composite prompt
  routes; it does not decide.
* **No second source of truth.** If the HUD needs a fact the core does not
  hold, the core gains a read-only projection of it — the HUD does not
  compute it.
* **No voice approvals**, in any phase, including a "temporary" one.

---

## 8. Testing strategy

Both teams follow the same house rules: **no test hits the network, and no
test needs hardware.**

| Suite | Location | Covers |
|---|---|---|
| Voice unit | `tests/test_voice*.py` | Text cleaner, wake event handling, barge-in, PCM buffering — with fixture PCM, no microphone |
| Voice adapters | `tests/test_voice*.py` | Protocol compliance of the STT/TTS/wake adapters, with stub models |
| HUD unit | `hud/` (Vitest) | Component rendering against fixture payloads |
| HUD contract | `tests/test_hud_api.py` | The API's shapes, against a core running with stub providers |
| Core support | `tests/` | The composite prompt's ordering, timeout and disconnect rules |
| Combined | `tests/test_voice_hud.py` | The M7 scenario end to end, with a stub provider and a stub TTS |

The combined test is the important one: it is the only test that would
catch the HUD and the Voice disagreeing about what happened.

---

## 9. The three plans, and how they fit

| Document | Owns | Status |
|---|---|---|
| `docs/voice/voice-architecture-plan.md` | The Voice subsystem: module layout, STT/TTS/wake provider audition, the voice turn lifecycle, error degradation | Written |
| `docs/hud/hud-architecture-plan.md` | The HUD: technology choice, the HTTP + event-stream API, the panel, the screens, the security model, the npm dependency analysis, the milestones, and twelve risks | Written |
| `docs/voice-hud-integration-plan.md` (this document) | The seam between them: the shared contract, the approval seam, ownership, build order | Written |

### 9.1 Points where this plan constrains the two team plans

* **Voice's §7.1 uses `CentralIntelligence.stream()` with
  `Source.VOICE`** — confirmed correct against the code.
* **Voice's §9 describes the HUD panel and the terminal fallback** — this
  document makes the composite prompt the concrete mechanism.
* **Voice proposes three new `UserSettings` keys** (`voice_enabled`,
  `push_to_talk`, `barge_in_enabled`). The HUD's settings screen (ROADMAP
  7.3) will edit the same file, so the two teams must agree on the schema
  before either writes code. **This is an open decision** — see §10.
* **The HUD needs two facts the core does not expose** (provider payloads
  and provider pricing). Both need core support in M0.

### 9.1a Two corrections the Voice plan needs

Checked against the code and against the plan's own dependency table.

1. **The TTS adapter's stated dependency is wrong.** Voice §3.5 and §18
   give the adapter's constructor as `KokoroTTS` wrapping `kokoro.KPipeline`,
   and §15 lists `kokoro` + `soundfile` + `misaki[en]` as the TTS stack.
   But §16.1's risk table then says "Kokoro requires PyTorch runtime" and
   §16.1's mitigation is to "use PyTorch CPU-only wheels" — and the §15
   dependency table does not list `torch` at all. Either the adapter uses
   the `kokoro` package (which pulls `torch` transitively) or it uses an
   ONNX export (which does not). **The Voice plan must state which one it
   is**, because it changes the install size by roughly an order of
   magnitude and the `torch` entry is missing from the dependency table
   either way. §16.1's "defer ONNX export of Kokoro to Phase 8" is also
   inconsistent with §5.2, which lists "onnxruntime export optional" as a
   property of the recommended adapter.

2. **A `torch` entry is missing from §15's dependency table** for the same
   reason. The house rule is "no new dependency without a clear reason",
   and a table that omits the largest dependency in the stack cannot
   justify it. If the ONNX route is taken, `torch` leaves the stack
   entirely — which is also the better answer for a local install, and is
   the one the plan should recommend rather than defer.

Neither of these changes the architecture. Both change what the owner
would have to install, and the owner is the one who decides that.

### 9.2 Where the plans agree without coordination

* Both treat `Source.VOICE` as a recorded origin, never a behavioural
  switch.
* Both keep the gate semantics untouched and put approval on the HUD.
* Both refuse to let the voice path approve anything.
* Both say the interface layer holds no authoritative state.

---

## 10. Open decisions for the owner

These need the owner's answer before implementation starts. None of them
can be resolved by the teams alone.

1. **Voice settings schema.** The Voice team proposes three new
   `UserSettings` keys; the HUD will edit the same file. The current
   settings API is not shaped for a partial write: `UserSettings.save()`
   writes a fixed payload (`casper/core/config.py:272`) and
   `from_dict()` rejects any key it does not know (`config.py:247`), so
   the HUD must send the whole settings object and the core must be
   extended for every new key. Should the HUD write settings through the
   core's `UserSettings` API (so validation and defaults live in one
   place), or should settings get their own core-side service that both
   the HUD and Voice read? *Recommendation: the HUD writes through the
   core's `UserSettings` API — one schema, one validation path, one place
   the defaults live. It needs one addition first: a `save()` that writes
   the current field set rather than a hardcoded payload, so adding a
   Voice key does not silently drop it on the next write.*

2. **The provider-call projection.** ROADMAP Phase 7 requires the UI to
   show what a provider call sent. This needs a new redacted, read-only
   view of the provider request. Should it be opt-in per request (off by
   default, on for the trace view) or always on? *Recommendation:
   opt-in, with redaction always applied.*

3. **Retaining run history.** The agent monitor needs past runs, and the
   core currently discards a run's history when it ends (§5.2). How long
   should a run be kept — for the session only, for the conversation's
   life, or written to disk like the audit log? *Recommendation: keep it
   in memory for the session, alongside the audit log's entries, and let
   the conversation's own transcript carry the durable part. A run's tool
   calls are already in `audit.jsonl`; the retained history is what makes
   them *grouped* by request.*

4. **The wake-word model.** The Voice plan recommends `openWakeWord` and
   notes that its pretrained models are **CC BY-NC-SA 4.0** — a
   non-commercial licence, while the code is Apache-2.0. For personal use
   this is fine, but the licence must be recorded rather than glossed.
   Should a custom "Hey Casper" model be trained, and does the NC-SA
   licence on the pretrained models need the owner's explicit acceptance?

5. **Voice dependency footprint.** The Voice plan's optional extra pulls in
   `faster-whisper`, `kokoro`, `torch` (CPU), `openwakeword`,
   `onnxruntime`, `sounddevice` and `soundfile` — on the order of
   gigabytes. Acceptable for a local-only install, but the owner should
   know the number before it is installed. **This number depends on the
   unresolved TTS question in §9.1a**: the ONNX route for Kokoro drops
   `torch` from the stack and roughly halves the download; the PyTorch
   route does not. The owner should decide the TTS runtime before deciding
   the footprint.

6. **Auth for the local API.** A per-session token printed to the console
   is the plan's proposal. The owner may prefer a different scheme. The
   HUD plan also asks how the token reaches the browser — a URL fragment
   (recommended), a console paste, or a file — and that is a security
   decision the owner should make rather than the team.

7. **The HUD's own open questions.** The HUD plan lists seven of its own
   (§11.5 there): the token delivery scheme above; where the per-model
   price table lives; whether the provider-call projection stores the
   full request or a structured summary; the unknown-key policy for
   `UserSettings.from_dict()`; which view the HUD opens on; whether to
   render markdown (the HUD plan recommends plain text in v1 — a markdown
   renderer is an HTML-injection surface); and the cost display
   granularity. None of these blocks the other teams; they are the HUD
   team's to settle with the owner.

---

## 11. Definition of Done for the combined feature

The combined Voice + HUD feature is done when all of these hold:

- [ ] A spoken request reaches `CentralIntelligence` with
      `Source.VOICE`, and the response is spoken back — with the full
      response also available as text.
- [ ] Every action in a voice turn is visible in the HUD and in the log,
      under the same `request_id`.
- [ ] A sensitive tool call during a voice turn is approved from the HUD
      panel and is recorded in the audit log exactly as a terminal approval
      would be.
- [ ] With the HUD absent, the same approval works in the terminal.
- [ ] With the HUD attached but disconnected mid-prompt, the call is
      denied and the run continues.
- [ ] A spoken approval never approves anything.
- [ ] A critical-tier prompt names the exact target in both the panel and
      the announcement.
- [ ] The HUD process cannot reach the filesystem, the process table, or
      any tool except through the core.
- [ ] The HUD's API is unreachable from another machine and from another
      browser origin.
- [ ] The HUD holds no state that does not exist in the core.
- [ ] The M7 combined test passes with no network and no hardware.

---

## 12. Appendix — the core seams this plan depends on

Every symbol below was verified against the code in this repository. If one
of them moves, this document moves with it.

| Seam | Location |
|---|---|
| `Request`, `Source.VOICE`, `request_id` | `casper/core/models.py:87`, `:33`, `:91` |
| `PermissionDecision` | `casper/core/models.py:171` |
| `correlated()` context manager | `casper/core/logging.py:88` |
| `redact()` | `casper/core/logging.py:67` |
| `register_secret()` | `casper/core/logging.py:52` |
| `Core.health_report()` | `casper/core/lifecycle.py:84` |
| `Subsystem` protocol | `casper/core/lifecycle.py:33` |
| `SystemConfig`, `UserSettings` | `casper/core/config.py:145`, `:234` |
| `CentralIntelligence.stream()`, `.last_info` | `casper/intelligence/central.py:232`, `:135` |
| `ExecutionInfo` | `casper/intelligence/central.py:44` |
| `PermissionGate.check()`, `ApprovalPrompt` | `casper/permissions/gate.py:96`, `:43` |
| `PermissionGate.announce()` | `casper/permissions/gate.py:220` |
| `ToolDefinition.target_detail` | `casper/tools/definition.py:74` |
| `Usage` (token counts, no price) | `casper/providers/events.py:55` |
| `AuditLog.record()`, `.entries` | `casper/permissions/audit.py:77`, `:72` |
| `_ConsoleApprovalPrompt` | `casper/cli.py:416` |
| `Orchestrator.announce` | `casper/orchestration/orchestrator.py:104` |
| `RunHistory` | `casper/orchestration/history.py:39` |
| `Orchestrator.run(request_id=...)` | `casper/orchestration/orchestrator.py:110` |
| `RunResult` (history is dropped by the caller) | `casper/orchestration/orchestrator.py:68` |
| `ConversationManager` browse/search/export API | `casper/conversations/manager.py:186` |
| `MemoryManager` browse/edit/delete API | `casper/memory/service.py:90` |
| `untrusted.fence()` | `casper/core/untrusted.py` |
| Core wiring and subsystem registration | `casper/cli.py:1082` (`run`), `:1101` (`Core()`) |
