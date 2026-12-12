# Milestone 7 — Agent Ecosystem: Proposal and Architecture Plan

> **Status: IMPLEMENTED (Milestone 7). This file is the historical proposal.**
>
> The owner approved this plan with two changes to it, so where the plan and
> the shipped implementation differ, **the implementation is correct**:
>
> * **§7.3's deferred controls shipped in this milestone.** The owner required
>   canonical path validation, traversal and symlink-escape prevention, size
>   limits, and prompt-injection protection *now*. Both landed: `read_file`
>   enforces the path rules (`casper/tools/files.py`), and every tool output is
>   fenced as untrusted data (`casper/orchestration/orchestrator.py`).
> * **The Research agent's web search did not.** It still waits for Milestone 8,
>   because no search backend or credential exists.
>
> For the shipped state, read [ROADMAP.md](../ROADMAP.md) Phase 3 (authoritative),
> [ARCHITECTURE.md](../ARCHITECTURE.md) §3.5, §3.6, §3.13 and §3.17, and
> [README.md](../README.md) "Agents and tools".
>
> This document records a proposal, not a commitment. Phase status is
> authoritative only in ROADMAP.md.

---

## 1. Milestone 7 objectives

Milestone 7 turns CASPER from *one assistant that talks* into *one assistant that
can act* — carefully, visibly, and only when allowed.

**The objective.** CASPER can delegate a request to a focused agent, that agent
can request a tool, every tool request passes a permission gate, and the whole run
is reconstructable afterwards.

**What "done" means for this milestone:**

1. A request routed to an agent performs a tool call and returns a correct answer.
2. A new agent is added by writing a definition file — no orchestrator or core code
   changes. *(This is a ROADMAP Phase 3 Definition of Done item, so it gets a test
   that proves it, not just a claim.)*
3. An agent can only invoke tools on its allowlist; anything else is refused
   **before** it reaches the executor.
4. A tool call blocked by the permission gate returns an error the model can
   respond to, rather than aborting the run.
5. The orchestrator enforces tool-call count, wall-clock and nesting-depth limits,
   and reports which limit was hit.
6. Every run is reconstructable from the logs: model, tool calls, permission
   decisions, outcome, duration.
7. The owner can see the tool call as it happens, and can refuse it.

**What this milestone deliberately is not.** Milestone 7 ships the *machinery* of
acting safely. It does not ship the dangerous actions. The system tools, the
desktop automation, the shell and the web search all land in Milestone 8
(Phase 6), behind a gate that Milestone 7 proves works.

**Why this milestone now.** The two upstream Phase 2 items that Phase 3 depends on
— the agent-default routing signal and the policy-filter signal — are explicitly
deferred to the orchestrator by ARCHITECTURE.md §3.3. And the provider-side
prerequisite ("the model must be able to emit tool calls") has now been **verified
working** against the live gateway, so the risk that shaped this plan is gone.

### 1.1 Verified against the live gateway

The feasibility of Phase 3 was established by probing the local OmniRoute gateway
(read-only; nothing was written and no model behaviour was changed):

| Probe | Result |
|---|---|
| Gateway reachable | ✅ (401 without auth, works with the credential) |
| Model emits a tool call | ✅ `finish_reason: tool_calls`, correct name and JSON arguments |
| Full round-trip (call → result → final answer) | ✅ *"It's currently **14:35** in Amsterdam."* |
| Tool call inside a **streamed** response | ✅ delivered as `delta.tool_calls` |
| `tool_choice="none"` suppresses tools | ✅ returns text only |
| Exact token usage | ✅ `prompt_tokens=4, completion_tokens=43, total_tokens=47` — non-streaming **and** streamed (`stream_options={"include_usage": True}`) |
| Real model id | ✅ the response says `gemma-4-26b-a4b-it`, not the requested `auto/best-chat` |

Two findings from this table change the roadmap and are carried into the scope:

- **ROADMAP.md task 2.11 is understated.** It currently says the provider reports
  neither token counts nor cost. The gateway **does** report exact token counts.
  Cost is still genuinely unavailable — no price per model surfaces through the
  OpenAI-compatible interface — so 2.11 stays Partial, but for a narrower reason
  than the file claims. Milestone 7 corrects the wording.
- **`ExecutionInfo.answered_by` already exists and is never set.**
  (`casper/intelligence/central.py:56`.) The data has been available all along.
  Milestone 7 fills it in, which retires the "the owner must be able to tell
  *which* model produced an answer" risk in ARCHITECTURE.md §0.1.

---

## 2. Remaining Phase 3 tasks

Phase 3 (Agent Ecosystem) is currently **Planned** in ROADMAP.md. None of its nine
tasks has started. All nine are in scope for Milestone 7.

| # | Task | Scope in this milestone | Notes |
|---|---|---|---|
| 3.1 | Agent definition | **In scope** | A declarative bundle: name, system prompt, tool allowlist, model preference, memory scope. Loaded from a file; no code change to add one. |
| 3.2 | Agent registry | **In scope** | Register, look up and list agents by name and capability. |
| 3.3 | Agent selection | **In scope** | Explicit request → keyword/capability match → default. The reason is always reported, like the model router does. |
| 3.4 | Tool definition | **In scope** | Name, description, JSON-schema input, risk class, required scope. The schema is what the model sees. |
| 3.5 | Tool calling loop | **In scope** | Model proposes a tool → permission gate → execute → return result → repeat until the agent answers or a limit is hit. |
| 3.6 | Agent orchestration | **In scope** | Context building, limits (tool-call count, wall-clock timeout, nesting depth), failure handling, result aggregation. |
| 3.7 | First agents | **In scope** | General, Research, Developer, System — as declared bundles. |
| 3.8 | Tool result contract | **In scope** | Structured success/error results returned to the model as tool results, including denial of permission as a recoverable error. |
| 3.9 | Agent run history | **In scope** | Every run recorded: agent, model, tool calls, permissions, outcome, duration, cost. |

### 2.1 Phase 2 work this milestone also completes

| Phase 2 task | What lands here |
|---|---|
| 2.5 — Model routing | The **agent-default** and **policy-filter** signals. ARCHITECTURE.md §3.3 says these "arrive with the orchestrator (agents), the policy layer" — this is that arrival. |
| 2.11 — Cost and usage tracking | **Exact token counts** (now available) and the **real model id** via `answered_by`. Cost totals remain outstanding, because the provider still reports no price. |

### 2.2 Phase 2 and Phase 4 items explicitly *not* in scope

- **2.6 — Fallback chain.** Deferred by D11 (one provider, no fallback chain). It returns
  when a second provider exists. The `Selection` already carries the candidate list so a
  future chain has somewhere to live; nothing walks it today, and Milestone 7 does not walk it.
- **4.3 — Automatic memory extraction.** Still designed-for-but-not-enabled, per D15.
- **4.7 — Short-term working buffer.** The conversation history is the in-process buffer today.
- **8.12 — At-rest encryption.** Deferred with the limitation documented (D23). See §10.

---

## 3. Proposed agent ecosystem architecture

### 3.1 The shape

```
                    ┌──────────────────────────────────────┐
   CLI  ──────────► │        Central Intelligence           │
   (later: UI,      │  (casper/intelligence/central.py)    │
    voice)          │  classify → route → orchestrate     │
                    └───────────────────┬──────────────────┘
                                        │ task-shaped request
                    ┌───────────────────▼──────────────────┐
                    │        Agent Orchestrator            │
                    │  (casper/orchestration/)             │
                    │  context • limits • loop • aggregate │
                    └──┬────────────┬───────────────┬─────┘
                       │            │               │
        ┌──────────────▼──┐   ┌─────▼────────┐   ┌──▼──────────────┐
        │ Agent Registry  │   │ Tool Registry│   │  Permission     │
        │ (declarative    │   │ (schemas +   │   │  Gate           │
        │  bundles)       │   │  risk class) │   │ (4 tiers)       │
        └─────────────────┘   └──────┬───────┘   └──┬──────────────┘
                                     │              │
                                     │        ┌─────▼──────────┐
                                     │        │  Audit Log     │
                                     │        └────────────────┘
                                     │              │ allow / deny
                    ┌────────────────▼──────────────▼─────┐
                    │            Tool Executor             │
                    │  validate → scope → execute → result │
                    └───────────────────┬──────────────────┘
                                        │
                    ┌───────────────────▼──────────────────┐
                    │          Conversation Engine         │
                    │   (system prompt + history + mem)   │
                    └───────────────────┬──────────────────┘
                                        │
                    ┌───────────────────▼──────────────────┐
                    │        Provider Layer (events)       │
                    │  text deltas • tool calls • usage    │
                    └──────────────────────────────────────┘
```

### 3.2 The one structural change: the provider yields events, not strings

This is the central design decision of the milestone.

`Provider.complete()` today returns `AsyncIterator[str]`. A tool call is not text —
it is a structured request with a name and arguments. Carrying tool calls in
strings would mean encoding JSON in prose and parsing it back, which is exactly
the kind of provider-specific string-matching ARCHITECTURE.md §3.2 forbids.

So the provider contract becomes event-shaped:

```python
@dataclass(frozen=True, slots=True)
class ProviderEvent:
    """One thing the provider produced.

    Three kinds, and only three:
      * TEXT      — a fragment of the answer.
      * TOOL_CALL — the model is asking for a tool to be run.
      * USAGE     — the provider's own accounting for the request.
    """
    kind: EventKind
    text: str = ""
    tool_call: ToolCallRequest | None = None
    usage: Usage | None = None
```

**This change is additive.** The existing `str` yield becomes
`ProviderEvent(kind=TEXT, text=...)`. A thin `complete_text()` wrapper keeps every
existing caller working, and every existing provider test keeps its meaning. The
`ConversationEngine`'s history rules are untouched: a turn still commits only when
the stream completes.

**Tool calls arrive fragmented.** OpenAI streams a tool call's arguments in
fragments that the caller must reassemble, and the gateway's behaviour must not
be assumed. The adapter reassembles by `index` and emits a single, complete
`TOOL_CALL` event. *(Note: in the live probe the gateway delivered the arguments
in one chunk rather than the usual per-character fragments — so the reassembly
must be defensive even though this gateway does not currently require it.)*

### 3.3 What stays exactly where it is

| Component | Change in Milestone 7 |
|---|---|
| `casper/memory/` | **Untouched.** Memory scope is *read* by the agent's context builder, never written by the agent path. |
| `casper/conversations/` | Extended to record tool calls and results as transcript messages, keeping the Milestone 6 invariants intact. |
| `casper/conversation/engine.py` | Gains the ability to accept tool results as context; otherwise unchanged. |
| `casper/intelligence/router.py` | Gains the agent-default and policy-filter signals. Otherwise unchanged. |
| `casper/core/models.py` | `ToolCall`, `ToolResult`, `PermissionTier`, `Decision` and `PermissionDecision` already exist — this milestone fills them in rather than inventing new types. |

---

## 4. Components and responsibilities

### 4.1 New package: `casper/tools/`

| Module | Responsibility |
|---|---|
| `definition.py` | `ToolDefinition` — name, description, JSON-schema input, risk class (`PermissionTier`), required scope. The schema is what the model sees. Validated at construction: a malformed schema is a loud failure, not a runtime surprise. |
| `registry.py` | `ToolRegistry` — register, look up, list by name and by risk class. The registry is the only place a tool name appears. |
| `executor.py` | `ToolExecutor` — takes a validated tool call, resolves the scope, runs it, returns a structured `ToolResult`. Never runs a tool that the registry does not know. |

### 4.2 New package: `casper/permissions/`

| Module | Responsibility |
|---|---|
| `gate.py` | `PermissionGate` — the four-tier decision (below). The gate is the **only** path to a side effect. |
| `audit.py` | `AuditLog` — every decision recorded: tool, arguments, requesting agent, timestamp, decision. Approved, denied, auto-approved and timed-out alike. |

> **Note on the existing types.** `casper/core/models.py` already defines
> `PermissionDecision` (tool, tier, decision, reason, timestamp) and
> `ToolCall` (call_id, name, arguments, agent). `PermissionDecision` does **not**
> yet carry the *arguments* or the *requesting agent*, which the audit trail
> requires, so this milestone extends it rather than inventing a parallel type.
> Likewise `ToolResult` (call_id, success, output, error) gains a `recoverable`
> flag — see §5.2.

### 4.3 New package: `casper/agents/`

| Module | Responsibility |
|---|---|
| `definition.py` | `AgentDefinition` — name, system prompt, tool allowlist, model preference, memory scope. |
| `registry.py` | `AgentRegistry` — load from `<data_dir>/agents/*.json` (or TOML), look up by name, list by capability. A new agent is a new file. |
| `selection.py` | `AgentSelector` — explicit request → keyword/capability match → default. Always returns the reason. |

### 4.4 New package: `casper/orchestration/`

| Module | Responsibility |
|---|---|
| `orchestrator.py` | The loop: build the agent's context, call the model, handle a tool request, come back. Aggregates the final answer for the Central Intelligence. |
| `limits.py` | `RunLimits` — max tool calls, wall-clock timeout, max nesting depth. A limit hit is **reported**, never retried indefinitely. |
| `history.py` | `RunHistory` — the record of one run: agent, model, tool calls, permission decisions, outcome, duration, token usage. |

### 4.5 Extended: `casper/providers/`

| Module | Change |
|---|---|
| `events.py` (new) | `ProviderEvent`, `EventKind`, `ToolCallRequest`, `Usage`. The vocabulary above the provider boundary. |
| `base.py` | The `Provider` protocol gains `complete_events()`; `complete()` stays as the text-only convenience wrapper. |
| `openai_compat.py` | Pass tool schemas; surface tool-call fragments and reassemble them; request usage; capture the real model id. |

### 4.6 Extended: `casper/intelligence/`

| Module | Change |
|---|---|
| `router.py` | The agent-default and policy-filter signals. A policy-filtered model is skipped and the skip is reported. |
| `central.py` | Route task-shaped requests to the orchestrator; fill `answered_by` with the real model id; carry exact token usage. |

### 4.7 The four-tier permission model

ARCHITECTURE.md §3.17 defines the tiers; this is how they behave in code:

| Tier | Behaviour | Example in Milestone 7 |
|---|---|---|
| **Safe** | Auto-approved; may run silently (still logged and audited) | Read a file inside the whitelisted directory |
| **Routine** | Auto-approved by default, announced | (no routine tools ship in this milestone) |
| **Sensitive** | Ask each time; a "remember my choice" option may exist | (no sensitive tools ship in this milestone) |
| **Critical** | Ask **every** time, with the exact target stated; a stored preference can **never** auto-approve it | (no critical tools ship in this milestone) |

Three rules the gate must never break, because the ROADMAP Phase 3 Definition of
Done requires each of them:

1. **A denial is recoverable.** A refused tool call returns an error *as a tool
   result* to the model. The run continues; the model may choose another path or
   report the blockage. The run is not aborted.
2. **A timed-out prompt is a denial.** Never an approval.
3. **The critical tier always asks**, naming the exact target, regardless of any
   stored preference. There is no "delete everything" shortcut.

**Tier population.** Milestone 7 ships **safe** tools only, precisely so that the
gate's *denial* and *limit* paths can be exercised without a dangerous action
being one misclick away. The sensitive and critical tiers ship in Milestone 8
with the tools that need them. A gate with an empty tier is untested; a gate
tested against real destructive tools is risky. Milestone 7 tests the tiers
directly against the gate with synthetic tools.

### 4.8 The first real tool

**Recommendation: a local, read-only file tool** — `read_file`, scoped to a
whitelisted directory.

Reasoning:

- It needs **no credential and no network**, so the whole loop can be proven
  immediately and offline.
- It is genuinely useful to the owner and to the Developer agent.
- It is *safe*-tier: reading a file the owner asked about changes nothing.
- It proves the parts that matter — schema, allowlist, gate, executor, result
  contract, transcript recording, audit — without introducing an untrusted-content
  surface.

**The alternative is web search** (the MVP slice in ROADMAP.md §2.2), which needs
a search backend and its own credential — a decision ROADMAP Phase 6 defers —
and which introduces a prompt-injection surface that deserves its own milestone and
its own defence tests. Web search is Milestone 8.

*(This is the one point where the plan asks for a decision rather than stating one.
The recommendation stands unless the owner prefers web search first; see §11.)*

### 4.9 The first agents

All four are declarative bundles. Two are functional in this milestone (their
allowlists contain tools that exist); two are declared and selectable but hold no
tools until Milestone 8 ships the tool sets they are for.

| Agent | Purpose | Tools | Model tier |
|---|---|---|---|
| **General** | Default conversation and open-ended requests | `read_file` | mid tier |
| **Research** | Web search, fetch, synthesize with sources | *(none yet — Milestone 8)* | mid/high tier |
| **Developer** | Codebase questions, build/debug assistance | `read_file` | high tier |
| **System** | Desktop and system operations | *(none yet — Milestone 8)* | mid tier |

---

## 5. Tool execution and permission model

### 5.1 The loop, step by step

This is ARCHITECTURE.md §5.1's state machine, made concrete:

```
1. Central Intelligence classifies the request as task-shaped.
2. Agent Selector picks an agent, and says why.
3. Orchestrator builds the agent's context:
       agent system prompt
     + relevant memories (memory scope)
     + the agent's allowed tool schemas
     + the conversation so far
     + the new request
4. Provider call.
5. Provider returns events.
   ├─ TEXT   → accumulate as the answer
   ├─ USAGE  → record the exact token counts
   └─ TOOL_CALL →
        a. Is the tool on the agent's allowlist?
             NO → refuse it as a tool result (recoverable), log it, go to 5d
             YES → continue
        b. Does the tool's risk class require a decision?
             SAFE      → auto-approve (audited)
             ROUTINE   → auto-approve and announce (audited)
             SENSITIVE → ask the owner; a timeout is a denial
             CRITICAL  → ask the owner, naming the exact target; a timeout is a denial
        c. Tool Executor validates the arguments against the schema, resolves the
           scope, runs the tool, and returns a structured ToolResult.
        d. The ToolResult (success **or** failure **or** denial) is appended as a
           tool-role message and the loop returns to step 4.
6. The provider returns a final answer with no tool call → the run is complete.
7. The run's metadata is recorded: agent, model, tool calls, permission decisions,
   outcome, duration, tokens.
```

### 5.2 The tool result contract

ROADMAP.md task 3.8: *"Structured success/error results returned to the model as
tool results, including denial of permission as a recoverable error."*

The core `ToolResult` type already exists in `casper/core/models.py` — `call_id`,
`success`, `output`, `error`. It is enriched with one field to carry everything
the model needs to recover:

| Field | Meaning |
|---|---|
| `call_id` | ties the result to the call that asked for it |
| `success` | whether the tool ran successfully |
| `output` | what the tool produced |
| `error` | what went wrong — a validation failure, a denied permission, a limit hit, or an execution error |
| `recoverable` | whether the model may reasonably try something else |

**A denial is `success=False`, `recoverable=True`**, with an error message written
as guidance rather than as a scolding: *"permission denied — the owner declined to
read that path. Try a different path, or answer without it."* The model gets a
usable outcome, not a dead end.

### 5.3 Limits

ROADMAP.md task 3.6 and the Phase 3 Definition of Done require three hard limits.
A limit hit is **reported** — it ends the run cleanly and says which limit was
hit. It is never retried indefinitely.

| Limit | Default | Why |
|---|---|---|
| Max tool calls per run | 8 | Stops a model that keeps proposing tools. |
| Wall-clock timeout per run | 120s | The v1 provider is already 20–40s per call (D10); a runaway loop must not run forever. |
| Max nesting depth | 1 | No agent may call another agent in this milestone. Depth 1 means an agent's tool calls run, but a tool cannot itself invoke an agent. |

### 5.4 What the owner sees

The owner's view is part of the design, not an afterthought. A tool call is
visible in three places:

1. **In the transcript** — as a tool-role message, so the conversation reads back
   correctly. Milestone 6's isolation and ordering invariants still hold: tool
   messages carry the conversation id and get a sequence number like every other
   message. The transcript already supports this: `Role.TOOL` exists in
   `casper/core/models.py`, `StoredMessage.to_message()` round-trips any role
   through `Role(self.role)`, and the exporter already labels tool messages
   *"Tool"*. **No transcript format change is needed** — only the recording path
   in the orchestrator is new.
2. **In the audit log** — every decision, with the tool, arguments and agent.
3. **In the terminal** — the call is announced as it happens, and a sensitive or
   critical call prompts before it runs.

### 5.5 Memory and the agent path

The agent's **memory scope** decides which memories may be injected into its
context. It is a *read* filter, not a write permission:

- An agent with scope `user` sees the owner's memories; an agent with scope `none`
  sees none.
- **No agent writes to the memory store in this milestone.** The write policy
  (D15 — explicit requests only) is unchanged, and the agent path does not get a
  back door around it. A memory is written only when the owner asks, through the
  same path as today.

---

## 6. Dependencies and implementation order

### 6.1 Dependencies

| Dependency | State |
|---|---|
| **Phase 2 complete** — the model must be able to emit tool calls | ✅ Verified working against the live gateway |
| **Phase 1 permission and logging foundations** | ✅ `PermissionTier`, `Decision`, `PermissionDecision`, `ToolCall`, `ToolResult` exist in `casper/core/models.py`; correlation-ID logging and secret redaction are in place |
| **Phase 2 routing** | ✅ The router, registry and classifier exist |
| **Phase 4 memory** | ✅ The `MemoryService` interface and the retrieval that feeds context |
| **Phase 4 conversations** | ✅ The transcript, with isolation (D20) and ordering (D21) already proven |
| **Phase 6 for real side-effecting tools** | Deferred by design — Milestone 8 |
| **New third-party dependencies** | **None.** Stdlib plus the already-installed `openai` SDK |

### 6.2 Implementation order

The order is chosen so that each step is testable before the next one depends on it.

| Step | Work | Depends on | Why here |
|---|---|---|---|
| **1** | Provider events: `events.py`, the `Provider` protocol, the adapter's tool/usage/model-id handling | — | Everything else speaks in events. Do it first. |
| **2** | `casper/tools/` — definition, registry, executor | 1 | The vocabulary the agent uses. |
| **3** | `casper/permissions/` — gate + audit log | 2 | The gate needs a tool definition to decide about. |
| **4** | `casper/agents/` — definition, registry, selector | 2 | Independent of the gate; needs only tool names. |
| **5** | `casper/orchestration/` — the loop, limits, run history | 1–4 | The loop needs all four. |
| **6** | The `read_file` tool and the four agent bundles | 2–4 | The concrete things the loop runs. |
| **7** | Router agent-default + policy-filter signals; `answered_by`; exact token usage | 1, 5 | Closes the two Phase 2 items. |
| **8** | CLI wiring: `/agents`, `/tools`, the approval prompt, tool visibility | 5–7 | Only worth wiring once the loop works. |
| **9** | Transcript recording of tool calls and results | 5 | Preserves the Milestone 6 invariants. |
| **10** | Documentation: decisions D24–D27, ARCHITECTURE implementation notes, ROADMAP status updates | all | Documentation ships with the behaviour it describes. |

**Steps 2, 3 and 4 are independent of each other** and could run in parallel, but
they are small enough that sequencing them costs little.

### 6.3 The decisions this milestone will need

Recorded here so they are decided deliberately rather than by accident:

| # | Decision | Recommendation |
|---|---|---|
| D24 | **Provider event vocabulary** | `TEXT` / `TOOL_CALL` / `USAGE` — three kinds, no more. |
| D25 | **Where agent definitions live** | Declarative files in `<data_dir>/agents/`. A new agent is a new file — the ROADMAP Definition of Done requires it. |
| D26 | **Where the tool allowlist is enforced** | In the **orchestrator**, before the permission gate and before the executor. A tool not on the list never reaches the gate, because the gate would otherwise have to be trusted to enforce it. Defence in depth: the executor *also* refuses an unregistered tool. |
| D27 | **Tool-call limit and timeout defaults** | 8 tool calls, 120s wall clock, nesting depth 1. Configurable, but with these defaults. |

---

## 7. Security considerations

### 7.1 The threat model

ARCHITECTURE.md §3.19 states it: *"CASPER's realistic risk is an agent acting
incorrectly or being talked into acting incorrectly."* The defences are narrow tool
allowlists, a permission gate on every side effect, explicit scopes for destructive
actions, and a complete audit trail. Milestone 7 implements all four.

### 7.2 Controls that ship in this milestone

| Control | Where | Test that proves it |
|---|---|---|
| **Allowlist enforcement** | Orchestrator, before the gate | A tool not on the agent's list is refused before the executor is reached. |
| **Permission gate on every side effect** | `permissions/gate.py` | Each of the four tiers is exercised directly against the gate. |
| **Critical always asks, naming the target** | `permissions/gate.py` | A critical action cannot be auto-approved by a stored preference. |
| **Timeout is a denial** | `permissions/gate.py` | A timed-out prompt denies; it never approves. |
| **Denial is recoverable** | `orchestration/orchestrator.py` | A blocked tool returns an error the model can respond to; the run continues. |
| **Hard limits** | `orchestration/limits.py` | Tool-call count, wall clock and nesting depth each hit deliberately; the run reports which limit was hit. |
| **Complete audit trail** | `permissions/audit.py` | Every decision — approved, denied, auto-approved, timed out — is recorded with tool, arguments, agent and timestamp. |
| **No agent writes to memory** | The agent path | The memory write policy (D15) is unchanged and has no back door. |
| **Secrets never in the log** | `core/logging.py` | The existing redaction boundary covers the new arguments and results. Tool arguments are treated as potentially sensitive. |

### 7.3 Controls that deliberately wait for Milestone 8

| Control | Why it waits |
|---|---|
| **Prompt-injection defence** | Retrieved web content is *data, never instruction* (ROADMAP 6.9). The first untrusted-content surface is web search, which lands in Milestone 8. Milestone 7's tools return content the owner already controls. |
| **Scope enforcement on paths** | The `read_file` tool is whitelisted to one directory, so a path-escape defence has nothing to defend yet. Milestone 8's shell and write tools need real path and command allowlists. |
| **Auditing of destructive actions** | No destructive tool ships in this milestone. The audit log is proven with safe tools first. |

### 7.4 Known limitations carried into this milestone

- **The transcript and memory stores are plaintext at rest (D23).** This milestone
  does not change that, and does not introduce encryption anywhere. The limitation
  is documented in ARCHITECTURE.md D23, ROADMAP.md task 8.12 and open question 14.
  A tool call and its arguments are recorded in the transcript like any other
  message — so a tool that reads a sensitive file puts that file's content in the
  plaintext transcript. **This is a reason the tool is scoped narrowly, and a
  reason the encryption decision matters more once more tools exist.**
- **The provider is free and unreliable (D10).** A timed-out provider call is
  indistinguishable from a slow one; the run reports the failure rather than
  retrying indefinitely.
- **One user, one machine.** No multi-tenancy, no cloud control plane, no account
  system. The permission gate exists to protect the owner from the agent, not to
  separate tenants.

---

## 8. Testing strategy

### 8.1 The principle

Every non-trivial branch gets a test. The permission and limit paths are tested
through a **fake provider that emits a scripted tool call**, so they are
deterministic, fast and need no network. Then a **live verification** against the
real gateway proves the whole path end to end.

### 8.2 Test areas

| Area | What is tested |
|---|---|
| **Provider events** | Tool-call fragments are reassembled into one complete call; a response with several tool calls yields several events; a text-only response is unchanged; usage is captured; chunks with empty `choices` are skipped; the real model id is captured. |
| **Provider regression** | All 403 existing tests still pass, unchanged. The existing `complete()` text contract keeps its exact meaning. |
| **Tool definitions** | A malformed JSON schema is a loud failure at construction; a schema-validating check rejects a bad argument set; the registry looks up by name and lists by risk class. |
| **Allowlist enforcement** | **A tool not on the agent's allowlist is refused before the executor is reached** — proven by asserting the executor was never called. |
| **Permission gate — four tiers** | Safe auto-approves; routine auto-approves and announces; sensitive asks; critical always asks and names the target. Each tier's decision is recorded. |
| **Permission gate — critical** | **A critical action cannot be auto-approved by a stored preference**, even one the owner saved earlier. |
| **Permission gate — timeout** | A timed-out prompt is a **denial**, never an approval. |
| **Denial path** | **A denied tool returns an error the model can respond to, rather than aborting the run** — the run continues, the model receives a recoverable error, and can choose another path or report the blockage. |
| **Limits** | Tool-call count, wall-clock timeout and nesting depth are each hit deliberately; **the run reports which limit was hit**. |
| **Agent registry** | **A new agent is added by writing a definition file — no orchestrator or core code changes.** The test writes a new file and asserts it is registered and selectable. |
| **Agent selection** | An explicit request wins; a keyword match selects the right agent; the default is the fallback; the reason is always reported. |
| **Run history** | **Every run is reconstructable**: agent, model, tool calls, permission decisions, outcome, duration, tokens. |
| **Audit log** | Every decision — approved, denied, auto-approved, timed out — is present with tool, arguments, agent and timestamp. |
| **Transcript** | Tool calls and results are recorded in the transcript with a role, and **the Milestone 6 invariants still hold**: they carry the conversation id, they are ordered by the store's sequence number, and two conversations never mix. |
| **Memory separation** | The agent path does not write to the memory store. The transcript is not written into the memory store, and a memory is never written into a transcript. *(The Milestone 6 invariant, re-proved.)* |
| **Separation of concerns** | The orchestrator never calls the OS directly; the tool executor never talks to a model; the permission gate never executes anything. |
| **Live verification** | Against the real gateway: a model proposes a tool, the gate approves or denies it, the tool result comes back, and the model answers from it. Mirrors the Milestone 6 live check. |

### 8.3 The regression bar

**All 403 existing tests must still pass, unchanged.** The provider contract change
is the one place where this is at risk, which is why it is specified as additive
and why step 1 of the implementation order is the event vocabulary.

### 8.4 Coverage of the ROADMAP Phase 3 Definition of Done

| Definition of Done item | Covered by |
|---|---|
| A request routed to the Research agent performs a search and returns a sourced answer | **Deferred to Milestone 8** — no search backend or credential exists yet (ROADMAP 6.7). The *mechanism* is proven with `read_file`. |
| A new agent is added by writing a definition file | Agent registry test |
| An agent can only invoke tools on its allowlist | Allowlist enforcement test |
| A tool call blocked by the permission gate returns an error the model can respond to | Denial path test |
| The orchestrator enforces tool-call count, wall-clock, and nesting-depth limits, and reports which limit was hit | Limits tests |
| Every run is reconstructable from the logs | Run history test |
| Tests cover allowlist enforcement, permission denial, and the limit paths | The three above, named explicitly |

**One item is deliberately deferred**, and it is the only one: the Research agent's
search depends on a web-search backend and its credential, which ROADMAP.md 6.7
defers to Phase 6. Every other Definition of Done item is met by this milestone.

---

## 9. Expected deliverables

### 9.1 New code

| Package | Files |
|---|---|
| `casper/tools/` | `definition.py`, `registry.py`, `executor.py`, `__init__.py` |
| `casper/permissions/` | `gate.py`, `audit.py`, `__init__.py` |
| `casper/agents/` | `definition.py`, `registry.py`, `selection.py`, `__init__.py` |
| `casper/orchestration/` | `orchestrator.py`, `limits.py`, `history.py`, `__init__.py` |
| `casper/providers/events.py` | The event vocabulary |
| Agent bundles | Four declarative definitions under `<data_dir>/agents/` |

### 9.2 Modified code

| File | Change |
|---|---|
| `casper/providers/base.py` | The `Provider` protocol gains `complete_events()`; `complete()` stays as the text wrapper. |
| `casper/providers/openai_compat.py` | Tool schemas, tool-call reassembly, usage, real model id. |
| `casper/conversation/engine.py` | Accept tool results as context. The history rules are otherwise unchanged. |
| `casper/conversations/records.py` | **No change needed** — tool-role messages already round-trip. The recording path in the orchestrator is new; the format is not. |
| `casper/intelligence/router.py` | The agent-default and policy-filter signals. |
| `casper/intelligence/central.py` | Route task-shaped requests to the orchestrator; fill `answered_by`; carry exact token usage. |
| `casper/cli.py` | `/agents`, `/tools`, the approval prompt, tool-call visibility. |

### 9.3 Tests

| File | Content |
|---|---|
| `tests/test_tools.py` | Tool definitions, registry, executor, allowlist enforcement. |
| `tests/test_permissions.py` | The four tiers, the critical rule, timeout-is-denial, the audit log. |
| `tests/test_agents.py` | Definitions, the file-based registry, selection, the reason. |
| `tests/test_orchestration.py` | The loop, the denial path, the three limits, run history. |
| `tests/test_provider.py` (extended) | The event contract and the adapter's tool handling. |
| `tests/test_cli.py` (extended) | The new commands and the approval prompt. |

### 9.4 Documentation

- **ARCHITECTURE.md** — decisions D24–D27; implementation notes for §3.3 (the new
  routing signals), §3.5, §3.6, §3.13 and §3.17; §5.1 updated to what is actually
  implemented; §2.2's component-relationship table updated for the new subsystems.
- **ROADMAP.md** — Phase 2's status and task 2.11's wording corrected (exact token
  counts *are* available); Phase 3's status moved to In Progress and its tasks
  marked Done or Partial as they land; the Phase 3 Definition of Done checklist
  updated, including the one deliberately deferred item.
- **README.md** — the new commands, the agent and tool directories, and what an
  agent run looks like.
- **CASPER.md** — §12 Project Status updated.

### 9.5 What the owner will be able to do

```
You: /agents
  General     default conversation and open-ended requests      tools: read_file
  Research    web search and synthesis                          tools: (none yet)
  Developer   codebase questions and debugging                  tools: read_file
  System      desktop and system operations                     tools: (none yet)

You: read the first 20 lines of casper/cli.py
CASPER: [tool] read_file {"path": "casper/cli.py", "lines": 20}
         ... the tool ran, the gate approved it, and the answer follows ...

You: /tools
  read_file   Read a file inside the project directory   safe   scope: project
```

---

## 10. Known limitations

Honest about what this milestone does not fix.

### 10.1 Carried forward from earlier milestones

| Limitation | Reference |
|---|---|
| **The transcript and memory stores are plaintext at rest.** Anything that can read the user's files can read every question, answer and tool argument. **Not fixed here, and no encryption is introduced.** | D23; ROADMAP 8.12; open question 14 |
| **No prompt-injection defence yet.** The first untrusted-content surface (web search) arrives in Milestone 8. | ROADMAP 6.9 |
| **Exact token counts are now available; cost is still not.** The provider reports no price per model, so the cost totals in 2.11 remain outstanding. | ROADMAP 2.11 |
| **The provider is free, slow and unreliable.** 20–40s per call, occasional mid-response failures. The gateway timed out on two of the six live probes during planning. Live verification will need generous timeouts. | D10; ARCHITECTURE §0.1 |
| **Automatic memory extraction is still off.** Memories are written only on an explicit request. | D15; ROADMAP 4.3 |
| **No fallback chain.** One provider; a failure is reported, not rerouted. | D11; ROADMAP 2.6 |
| **Context-window token counts are an approximation** for trimming — but the *usage* figures Milestone 7 records are the provider's exact counts, not estimates. | D18 |

### 10.2 Introduced by this milestone

| Limitation | Why it is acceptable, and when to upgrade |
|---|---|
| **Only safe-tier tools ship.** The sensitive and critical tiers are implemented and unit-tested against synthetic tools, but no real tool in the dangerous tiers exists yet. | The gate's decision logic is fully exercised by tests; the real tools arrive in Milestone 8 behind the gate that already works. |
| **No web search.** The MVP's search slice is Milestone 8, with its backend and credential decision. | ROADMAP 6.7 defers the backend choice; Milestone 8 decides it. |
| **One tool.** `read_file` proves the machinery but does not make CASPER broadly capable. | The point of this milestone is the loop, not the catalogue. |
| **No nesting.** Nesting depth 1 means an agent cannot call another agent. | Depth limits and the recursion guard are implemented and tested now, so raising the limit later is a configuration change. |
| **Tool arguments are recorded in the transcript and the audit log in the clear.** | They are part of the record of what happened. Both stores are plaintext (D23) — this is a further reason the encryption decision matters once more tools exist. |
| **The run history is in-memory for this milestone** unless the audit log is persisted. | The audit log's shape is settled here; persistence is a small addition once the format has survived use. |
| **The Research agent is selectable but has no tools.** | It is declared so the agent model is exercised with the real bundle shape; it does real work in Milestone 8. |

---

## 11. The one decision needed before implementation

Everything above is settled by the architecture and the roadmap. One point is a
genuine choice, and it is recorded here rather than buried:

> **Which tool set ships first?**
>
> - **Recommended: the local read-only `read_file` tool.** No credential, no
>   network, no untrusted content, safe tier. The whole loop — schema, allowlist,
>   gate, executor, result contract, transcript, audit — is proven immediately and
>   offline, with nothing dangerous one misclick away.
> - **Alternative: web search** (the MVP slice). It reaches the MVP's headline
>   capability sooner, but it needs a search backend and its own credential — a
>   decision ROADMAP.md 6.7 defers — and it introduces the prompt-injection
>   surface that ROADMAP 6.9 treats as a distinct security problem. Doing it in
>   this milestone means doing it without the injection defence.

**Recommendation: `read_file` in Milestone 7, web search in Milestone 8.** If the
owner would rather reach web search sooner, the change is small — but it should be
made as a decision, with the injection defence moved forward with it, not taken by
accident.

---

*CASPER — one milestone at a time. Nothing is complete until it runs.*
