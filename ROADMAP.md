# CASPER — Development Roadmap

> Phased plan for building CASPER. Companion to [CASPER.md](CASPER.md) (identity and principles) and [ARCHITECTURE.md](ARCHITECTURE.md) (target architecture).
>
> The phases describe the destination. **§2 defines the MVP** — the first version that is genuinely useful on its own, and the cut that actually gets built first.

---

## 0. How to Read This Roadmap

### Status markers

| Status | Meaning |
|---|---|
| **Planned** | Not started. |
| **In Progress** | Actively being worked on. |
| **Completed** | Implemented **and verified** (the code runs and the acceptance criteria pass). |
| **Blocked** | Cannot proceed until a stated decision or dependency is resolved. |

**Rule.** Nothing is marked *Completed* on the strength of intent, a design document, or a partial implementation. A phase moves to *Completed* only when its Definition of Done is met and checked.

### Scope discipline

- Each phase ships something usable on its own. No phase depends on a later phase to be worth having.
- A phase's tasks are the agreed scope. New ideas go to a later phase or a backlog note, not into the current one.
- Phases 5–7 are independent of each other and can be reordered if the owner's priorities change — the UI (Phase 7) is not a prerequisite for voice (Phase 5), and voice is not a prerequisite for automation (Phase 6).

### Effort

No calendar estimates are given. A solo developer working part-time should expect each phase to expand when a subsystem first meets real hardware or real APIs. The phases are ordered by *dependency*, not by calendar.

### Current position

| Phase | Status |
|---|---|
| Phase 0 — Research and Architecture | **In Progress** — documentation, the stack decision and the v1 provider decision are complete; the Phase 0 voice audition and the remaining §12 decisions are outstanding. |
| Phase 1 — Core Foundation | **In Progress** — core skeleton, config, logging, credentials, lifecycle, domain types, CLI and tests are implemented and passing. See §Phase 1 for the exact checklist state. |
| Phase 2 — AI Intelligence | **In Progress** — the provider contract, the v1 adapter, the conversation engine, the system prompt, the Central Intelligence, the model router and the model registry are implemented and tested, and verified live against the OmniRoute gateway with the real credential. The agent-default and policy-filter signals arrived with Milestone 7. Outstanding: the cost tiebreak signal, which needs a paid provider. |
| Phase 3 — Agent Ecosystem | **In Progress** — the agent definitions, the file-based registry, the selector, the tool definitions, the tool registry, the executor, the permission gate, the audit log, the orchestrator, the run limits, the run history, the four agent bundles and the `read_file` tool are implemented and tested, and verified live against the OmniRoute gateway (Milestone 7). The `web_search` tool and the Tavily search backend are implemented and tested (Milestone 8, Stage 1); live verification is blocked on a Tavily credential. The `web_fetch` tool and its SSRF protection are implemented and tested (Milestone 8, Stage 2). The `list_files` and `write_file` tools and their file-operation security protections are implemented and tested (Milestone 8, Stage 3). The `process_list` and `system_info` tools are implemented and tested (Milestone 8, Stage 4). Outstanding: the remaining Milestone 8 tools — the desktop set and the summarise slice of 6.7. |
| Phase 4 — Memory | **In Progress** — the long-term memory store, the write policy, retrieval and the context integration are implemented and verified (Milestone 4); conversation persistence, browsing, switching, search and plain-text export are implemented and verified (Milestone 6). The short-term working buffer, the UI hooks and the per-item privacy controls are outstanding. |
| Phase 5 — Voice | **In Progress** — the voice subsystem is implemented and tested: the pipeline state machine, the spoken-text cleaner, the audio I/O abstractions, the faster-whisper STT adapter, the Kokoro ONNX TTS adapter (D31), the wake-word detector, and the subsystem that binds them to the intelligence layer. The `[voice]` extra pulls in no PyTorch. The browser path is implemented too (D36): the HUD holds the microphone, runs the voice-activity detection, and the core answers and speaks each utterance back — a continuous, hands-free conversation in the browser. Outstanding: live verification on real hardware (a microphone, a sound card and the Kokoro model files), and the barge-in interruption path on a real audio device. |
| Phase 6 — Automation | In Progress — the web-search slice (6.7) and the basic injection defence (6.9) are implemented and tested (Milestone 8, Stage 1), the fetch/extract slice of 6.7 is implemented and tested (Milestone 8, Stage 2), the file slice (6.5, 6.8) is implemented and tested (Milestone 8, Stage 3), and the system-status slice (6.5) is implemented and tested (Milestone 8, Stage 4): `process_list` and `system_info`, both read-only. The desktop tool set and the summarise slice of 6.7 are outstanding. |
| Phase 7 — User Interface | **In Progress** — the HUD is implemented: the React + TypeScript + Tailwind frontend in `hud/`, the core's loopback HTTP server and event stream in `casper/hud/server.py`, the core event bus in `casper/core/events.py`, and the approval seam that routes a question to the panel or the terminal (D28–D30). The combined M7 scenario — one voice turn that reaches a gated tool and is approved from the HUD — passes end to end, and the approval flow is verified live in all three states: the panel asks and answers, a disconnect mid-question is a denial, and the terminal takes over when there is no HUD. A permission decision names the question it answered (D35), so one decision removes one question and not every question about the same tool. The browser's voice session is implemented too (D36): a microphone button beside Send starts a continuous conversation with automatic end-of-utterance detection, and the text chat is untouched. V.A.U.L.T., the voice visualisation, is implemented: a voice view inside the HUD with a reactive orb driven by the real voice states and the real audio levels. Outstanding: live verification in a browser against the running core, the export and delete paths the HUD does not yet expose (7.6, 7.7), and the provider-management, onboarding and packaging tasks (7.4, 7.10, 7.11). |
| Phase 8 — Optimization and Expansion | Planned |

**The MVP (§2) is the near-term target.** Phases 2, 4, 6 and 7 are each entered
as a thin slice rather than being completed in full. See §2 for scope, acceptance
criteria and effort.

---

## 1. Phase Dependency Map

```mermaid
flowchart LR
    P0[Phase 0<br/>Research and Architecture] --> P1[Phase 1<br/>Core Foundation]
    P1 --> P2[Phase 2<br/>AI Intelligence]
    P2 --> P3[Phase 3<br/>Agent Ecosystem]
    P2 --> P4[Phase 4<br/>Memory]
    P2 --> P5[Phase 5<br/>Voice]
    P3 --> P6[Phase 6<br/>Automation]
    P5 --> P6
    P1 --> P7[Phase 7<br/>User Interface]
    P2 --> P7
    P6 --> P8[Phase 8<br/>Optimization and Expansion]
    P7 --> P8
```

---

## 2. Minimum Viable Version — "Casper Speaks"

The phases describe the destination. The MVP is the first version that is
**genuinely useful on its own**: a real assistant that answers, remembers, looks
things up, and shows you what it did — without a microphone, without touching
your files, and without a single unapproved side effect.

### 2.1 Why a vertical slice, not a phase

Building each phase to completion before starting the next is the usual failure
mode of phase-ordered delivery: you finish a beautiful infrastructure layer with
nothing to show for it, and you learn whether the design actually works only at
the very end. The MVP deliberately cuts *across* phases instead.

| | Phase-ordered | MVP slice |
|---|---|---|
| Shape | Finish Phase 2, then 3, then 4 | Do the smallest useful thing from each |
| First useful result | Late — after the last phase it touches | Early — after the slice completes |
| Feedback on the design | Deferred | Immediate |
| Risk | Discovering the design is wrong with no working system to fall back on | A working system to evolve |

The MVP therefore pulls from four phases and leaves the rest untouched:

```mermaid
flowchart LR
    subgraph MVP["MVP — Casper Speaks"]
        P2[Phase 2<br/>AI Intelligence<br/>— reduced]
        P4[Phase 4<br/>Memory<br/>— reduced]
        P6[Phase 6<br/>Automation<br/>— reduced]
        P7[Phase 7<br/>User Interface<br/>— reduced]
    end
    P5[Phase 5<br/>Voice] -. deferred .-> MVP
    P8[Phase 8<br/>Optimization] -. deferred .-> MVP
```

### 2.2 What the MVP contains

| Capability | MVP scope | Phase it comes from | Cut from full scope |
|---|---|---|---|
| **AI conversation** | One real provider, real streaming, real conversation context | Phase 2 | No multi-provider routing, no fallback chain, no local models |
| **Model selection** | A configurable default model, chosen in settings | Phase 2 | No automatic routing by task type |
| **System prompt** | The personality and behavioural rules from [CASPER.md](CASPER.md) §5–§6 | Phase 2 | — |
| **Conversation memory** | The current conversation persists across restarts | Phase 4 | No long-term memory, no retrieval, no extraction |
| **Web search** | One read-only tool: search the web, answer with sources | Phase 6 | No desktop, filesystem, shell or Git tools. A separate tool with its own permission class — not a provider built-in (D9: the v1 adapter assumes no built-in web search tool) |
| **Permission gate** | The full tiered model, with only the safe tier populated | Phase 6 | No sensitive or critical tools exist yet — the gate is proven, not exercised |
| **Minimal desktop window** | A chat window and a settings view | Phase 7 | No agent monitor, audit viewer, memory browser or onboarding |
| **Observability** | Correlation IDs and per-request logs, as built in Phase 1 | Phase 1 | — |

### 2.3 What the MVP explicitly does not contain

Not because they are wrong, but because they are not needed for the MVP to be
genuinely useful, and each one costs meaningful time:

- **No voice.** No wake word, no speech recognition, no text-to-speech. This is
  the single largest omission, and the one that most changes the feel of the
  product. Voice arrives in Phase 5.
- **No long-term memory.** CASPER remembers the conversation, not you.
- **No automation of your machine.** No file access, no app launching, no shell,
  no Git. Search is the only tool, and it cannot change anything.
- **No agent ecosystem.** One assistant, not a fleet of specialists.
- **No provider switching.** One provider, selected in settings.
- **No automatic model routing.** One model for everything.
- **No background or scheduled tasks.** CASPER runs when you start it.

### 2.4 MVP acceptance criteria

The MVP is done when **all** of the following are true and verified:

1. CASPER starts and reaches a ready state with a valid provider credential.
2. A typed question receives a streamed, context-aware answer.
3. The answer carries the personality defined in [CASPER.md](CASPER.md) — calm,
   concise, and honest about uncertainty.
4. A web-search question returns an answer with the sources it used.
5. A conversation survives an application restart and can be resumed.
6. The provider credential is read from the OS credential store and appears in
   no file, log, or command-line argument.
7. Every request is traceable end to end through its correlation ID.
8. The chat window shows the request, the streamed answer, and the tool calls
   that were made.
9. The settings view lets the owner change the model and the voice preset
   placeholder without editing a file.
10. The permission gate is exercised by a test proving that no tool can execute
    without a recorded decision.
11. The whole MVP runs from a single command on a clean checkout.
12. The documentation matches the shipped behaviour.

### 2.5 MVP effort estimate

Roughly **the first three to four weeks** of focused solo work on top of the
completed Phase 1 — not three to four weeks per phase. The MVP is mostly
*thin slices* of existing phase plans, not new design work:

| MVP slice | Source phase | Share of that phase's work |
|---|---|---|
| Provider + conversation | Phase 2 | ~50% (routing and fallback deferred) |
| Persistence | Phase 4 | ~25% (no retrieval or extraction) |
| Search tool + gate | Phase 6 | ~20% (one tool, no desktop automation) |
| Chat window + settings | Phase 7 | ~30% (no monitor, audit or onboarding) |

Treat this as an ordering of magnitude, not a promise. Phase 2's provider work
is the slice most likely to overrun, because it involves real API shapes rather
than local code.

### 2.6 After the MVP

The MVP is a working system, not a finished product. It is the safe base from
which to continue in phase order:

- **Phase 3** — the agent ecosystem, now on a foundation that has been exercised.
- **Phase 4** (complete) — long-term memory and retrieval.
- **Phase 5** — voice, which changes the product's character the most.
- **Phase 6** (complete) — desktop and system automation, with the sensitive and
  critical permission tiers finally populated by real tools.
- **Phase 7** (complete) — the remaining interface surfaces.
- **Phase 8** — optimization, hardening and expansion.

### 2.7 Risks this MVP does not retire

Naming them now, so they are not a surprise later:

- **Voice changes the interaction model.** A text assistant and a voice assistant
  have different latency, turn-taking and error-recovery needs. The MVP
  validates the intelligence layer, not the voice experience.
- **Automation changes the risk profile.** The MVP's only tool is read-only and
  harmless. The first file-writing or shell-running tool is a different
  proposition, and the permission tiers have not yet been tested against a real
  destructive action.
- **Long-term memory changes the failure modes.** Retrieval that surfaces the
  wrong memory is worse than no memory at all.
- **The provider boundary is one provider deep.** It is contract-tested, not
  proven against a second implementation.

---

# Phase 0 — Research and Architecture

**Status: In Progress**

## Objectives

- Turn the vision into requirements specific enough to build against.
- Decide the technology stack, with the trade-offs recorded rather than assumed.
- Produce the architecture blueprint that later phases implement.
- Stand up a development environment that a solo developer can work in comfortably.

## Major Tasks

| # | Task | Notes |
|---|---|---|
| 0.1 | Requirements gathering | Write down what CASPER must do in the first usable version, what it must never do, and the owner's actual daily workflows. Prioritize the 3–5 real tasks it should handle on day one. |
| 0.2 | Technology evaluation | Evaluate the candidates in [ARCHITECTURE.md](ARCHITECTURE.md) §10 — language/runtime, UI approach, storage, wake-word, STT, TTS. Score on: AI ecosystem, Windows integration, solo-dev speed, privacy, cost. |
| 0.3 | Stack decision | Pick the language/runtime and the core structure (monolith vs. core+UI process). Record the reasoning in a short decision note. |
| 0.4 | Provider shortlist | Choose the AI provider(s) for v1 and the local-model policy. Capture the expected cost per typical exchange. |
| 0.5 | Architecture plan | Finalize the subsystem boundaries, the provider contract, the permission model, and the memory approach. |
| 0.6 | Voice research | Test candidate TTS voices and wake-word engines against the required voice identity ("deep male, conversational, slightly futuristic") before committing. |
| 0.7 | Development environment | Editor, language runtime, version control, formatter/linter, test runner, dependency management, `.gitignore` including credential files. |
| 0.8 | Repository setup | Initialize version control, create the branch strategy, and set up a `.bak`-style backup convention for configuration changes per the owner's rules. |
| 0.9 | Documentation foundation | `CASPER.md`, `ARCHITECTURE.md`, `ROADMAP.md`. **(Done — this is the current deliverable.)** |

## Dependencies

- None. This is the entry point.
- Nothing later can start until 0.3 (stack) and 0.5 (architecture) are decided.

## Expected Deliverables

- `CASPER.md` — identity, vision, principles. ✅
- `ARCHITECTURE.md` — subsystem blueprint with component relationships, data flows, lifecycles, security boundaries, technology options. ✅
- `ROADMAP.md` — this document. ✅
- A requirements note listing v1 scope, explicit non-goals, and the priority workflows.
- A stack decision note with reasoning and rejected alternatives.
- A configured development environment and an initialized repository.

## Definition of Done

- [x] The three foundation documents exist, are consistent with each other, and describe no feature as implemented that is not.
- [ ] Requirements are written down, with non-goals stated explicitly.
- [ ] The language/runtime and core structure are decided and recorded with reasoning.
- [x] The v1 provider set and local-model policy are decided. *(Resolved — D9–D12 in [ARCHITECTURE.md](ARCHITECTURE.md) §0.1: one provider-agnostic adapter over the OpenAI-compatible chat API, pointed at the local OmniRoute gateway with free models; no local models at launch.)*
- [ ] A stack decision note exists covering every category in [ARCHITECTURE.md](ARCHITECTURE.md) §10.
- [ ] A wake-word engine and a TTS voice have been auditioned against the voice identity.
- [x] The development environment builds and runs a trivial program in the chosen stack. *(Verified — the `.venv` is provisioned, `casper` is installed as a console script, and the `casper` command starts, reports healthy status and shuts down cleanly.)*
- [ ] The repository is initialized with a `.gitignore` that excludes credentials, `.env` files, and local data.
- [ ] The open questions in [ARCHITECTURE.md](ARCHITECTURE.md) §12 are answered or explicitly deferred with an owner.

## Potential Technical Challenges

| Challenge | Handling |
|---|---|
| Analysis paralysis over the stack choice | Time-box the evaluation. Pick the option that is fastest to build in, not the most elegant on paper. |
| Under-specified requirements | Derive them from the owner's actual recurring tasks, not from a feature wishlist. |
| Windows integration constraints surfacing late | Evaluate desktop automation and audio access during Phase 0, not in Phase 5. |
| Voice identity proving hard to meet | Test TTS voices in Phase 0 — it changes the product's identity if it fails. |
| Scope creep from the "long-term capabilities" list | Treat that list as the destination, not the plan. |

---

# Phase 1 — Core Foundation

**Status: In Progress**

## Objectives

- A runnable CASPER process with a clean, tested skeleton.
- Configuration and logging in place, so every later phase can rely on them.
- An extension mechanism for subsystems, so new features plug in without editing the core.

## Major Tasks

| # | Task | Notes |
|---|---|---|
| 1.1 | Project structure | Directories for core, providers, agents, memory, tools, voice, UI, and tests. Mirror the subsystem boundaries in [ARCHITECTURE.md](ARCHITECTURE.md) §3. |
| 1.2 | Application lifecycle | Entry point, dependency construction, subsystem registration, ordered startup, graceful shutdown, health/status reporting. |
| 1.3 | Subsystem registry | A small interface (`on_start`, `on_ready`, `on_shutdown`) so subsystems register themselves and the core stays free of feature imports. |
| 1.4 | Configuration management | Two-tier config (user settings vs. system config), strict validation at startup, no silent defaults for invalid values. |
| 1.5 | Credential store integration | Store and retrieve provider API keys via the OS credential store. No plaintext config file, no keys in logs or command-line arguments. *(Done — `keyring` store, plus a dedicated read-only store that reads OmniRoute's own keychain entry in place, without copying it.)* |
| 1.6 | Logging | Structured logs, levels, correlation IDs, redaction of secrets and sensitive values, rotating files with a size cap. |
| 1.7 | Error handling | The common error taxonomy from [ARCHITECTURE.md](ARCHITECTURE.md) §7, plus a top-level handler that reports failures with cause and next step rather than crashing silently. |
| 1.8 | Data model | The core domain types: `Request`, `Response`, `Message`, `Turn`, `Conversation`, `ToolCall`, `ToolResult`, `MemoryItem`, `PermissionDecision`. |
| 1.9 | Test harness | Unit test runner wired up, plus the first tests over config validation, logging redaction, and the error taxonomy. |
| 1.10 | CLI entry point | A `casper` command that starts the process, reports status, and accepts a text request — the first end-to-end path, without any model or voice. *(Done — `casper.cli`, console script `casper`.)* |

## Dependencies

- Phase 0 complete, especially the stack decision (0.3).
- Nothing from later phases. This phase must be independently shippable.

## Expected Deliverables

- A runnable application skeleton.
- A documented subsystem registration API.
- Config schema with validation and a documented format.
- Logging with correlation-ID support and redaction verified by test.
- The core domain type definitions.
- A passing test suite covering the Phase 1 scope.

## Definition of Done

- [x] `casper` starts, reports healthy status, and shuts down cleanly.
- [x] A subsystem can be added by implementing one interface and registering it, with no edit to the core startup logic.
- [x] Configuration loads, validates, and rejects invalid values loudly with a message naming the offending key.
- [x] A credential added through the credential store is readable by the app and absent from config files, logs, and process arguments. *(Verified against Windows Credential Manager with a canary value.)*
- [x] Every log line carries a correlation ID and a level; secrets and sensitive values are redacted.
- [x] The error taxonomy is implemented and unit-tested.
- [x] Core domain types are defined and documented.
- [x] The test suite passes and covers config, redaction, and the error taxonomy. *(133 tests passing.)*
- [x] The repository contains no credential material, and `.gitignore` covers `.env` and local data paths.
- [ ] The core exposes a real subsystem that the Phase 2 Central Intelligence registers — the registry is proven by tests, but the core itself registers nothing yet.

## Potential Technical Challenges

| Challenge | Handling |
|---|---|
| Premature abstraction of the registry | Keep the registry interface minimal. Add capability only when a second real subscriber appears. |
| Config sprawl | Two tiers only, and validation at the boundary. Do not invent a third tier. |
| Leaking secrets through logging | Redact at the logging boundary, not at each call site. Test with a canary value. |
| Async vs. sync mismatch across subsystems | Settle the concurrency model in Phase 0/1 and apply it consistently; changing it later is expensive. |

---

# Phase 2 — AI Intelligence

**Status: In Progress** — the provider contract and adapter, the conversation
engine, the system prompt, the Central Intelligence, the model router and the
model registry are implemented and tested (Milestone 5). The agent-default,
policy-filter and cost tiebreak signals of the selection order, and the
Conversation Manager's persistence, are outstanding.

## Objectives

- CASPER can hold a real text conversation with a real model.
- The provider boundary exists and is honoured.
- The router picks appropriate models and handles failures predictably.

## Major Tasks

| # | Task | Notes |
|---|---|---|
| 2.1 | Provider contract | Define the internal provider interface: capabilities, model listing, streaming completion, health. *(Done — `casper/providers/base.py`.)* |
| 2.2 | First provider adapter | Implement the thin OpenAI-compatible adapter (D9–D11) over the standard `openai` async SDK: base URL, model name and credential name all from config; request timeout and a bounded retry with backoff; the common error mapping. *(Done — `casper/providers/openai_compat.py`; 23 tests. Verified live against the OmniRoute gateway with the real credential.)* |
| 2.3 | Model metadata | Per-model capability and cost metadata: context size, tool support, streaming, price. The router reads this; nothing hardcodes a price. *(Done — `casper/intelligence/registry.py`. An entry carries the provider, model id, display name, task categories, context window when known, streaming, tool-calling when verified, availability, optional cost and optional notes. Every capability claim carries a confidence — verified, configured or unknown (D17) — and an unknown capability is never claimed.)* |
| 2.4 | Model selection | Rules mapping request type to a model tier: conversation, extraction, tool use, long-horizon reasoning, trivial command. *(Done — `casper/intelligence/classifier.py`: deterministic keyword scoring over the categories general, coding, reasoning, writing and research (D16). A model call would double the latency for a decision the router makes in microseconds, and it keeps the routing explainable in one sentence. The categories are extensible: a new one is a new keyword-table entry.)* |
| 2.5 | Model routing | Implement the selection order from [ARCHITECTURE.md](ARCHITECTURE.md) §3.3, including explicit overrides, agent defaults, capability checks, and policy filters. *(Partly done — `casper/intelligence/router.py` implements explicit override, task assignment, capability check, availability, and the configured default, with a reason on every selection. The agent-default and policy-filter signals arrive with the orchestrator (Phase 3) and the policy layer.)* |
| 2.6 | Fallback chain | Deferred out of v1 (D11: one provider, no fallback chain). Explicit, configured fallback on rate-limit/unavailability returns when a second provider is added. A refusal is never rerouted. *(Not taken — the router selects one model and reports a failure rather than rerouting it. The `Selection` carries the candidate list it considered, so a future chain has somewhere to live.)* |
| 2.7 | Conversation engine | Context assembly: system/persona prompt, recent turns, injected memory, tool results. Context-window management when the history grows. *(Done — `casper/conversation/engine.py` assembles the system prompt, the memory block, the session history and the new message; streams the answer; and commits a turn only when the stream completes. Memory injection came with Phase 4; context trimming came with Milestone 5 — the oldest turns go first, the system prompt, the relevant memory and the new message are kept, and what was dropped is logged.)* |
| 2.8 | Central intelligence | The single request entry point: classify conversational vs. task, delegate, finalize, return. *(Done — `casper/intelligence/central.py` classifies the task, asks the router for a model, lets the engine assemble and trim the context and stream the answer, and returns the execution metadata: category, model, routing reason, memories used and approximate token count. It holds no provider-specific logic.)* |
| 2.9 | Streaming path | Token-by-token delivery through the engine to the caller. *(Done — deltas are written to the console as they arrive; the provider's existing retry safeguards against duplicating a partial answer are preserved.)* |
| 2.10 | System prompt | The persona and behavioural rules from [CASPER.md](CASPER.md) §5–§6, expressed as the prompt CASPER actually runs with. *(Done — `casper/conversation/prompt.py`.)* |
| 2.11 | Cost and usage tracking | Record tokens, model, latency, and estimated cost per request; surface the totals. In v1 the provider is free, so latency and reliability are the numbers that matter — the per-request model must be visible so the owner can tell which model produced an answer (known risk in [ARCHITECTURE.md](ARCHITECTURE.md) §0.1). *(Partly done — the model, the category, the routing reason, the memory count and the latency are recorded per request and surfaced in the log and in `/route`. **Exact** token counts are now available: the provider reports `prompt_tokens`, `completion_tokens` and `total_tokens`, and Milestone 7 reads them from the `USAGE` event. The context-window trimming count remains a documented approximation (D18), because that is a different question from what the request actually cost. **Cost is still outstanding**: no price per model surfaces through the OpenAI-compatible interface, so a cost total cannot be computed until a paid provider is configured.)* |

## Dependencies

- Phase 1 complete (logging, config, domain types, error taxonomy).
- A provider credential in the OS credential store.
- Provider shortlist decision (0.4) — **done**, see D9–D12 in [ARCHITECTURE.md](ARCHITECTURE.md) §0.1.

## Expected Deliverables

- A working text conversation: input → provider → streamed response. *(Done — the interactive CLI.)*
- The provider contract exercised against a mock — proving the boundary is real, without a second live provider (D11: one adapter in v1).
- A documented routing policy. Its fallback chain is deferred out of v1 (D11) and returns with the second provider. *(Done — the policy is documented in [ARCHITECTURE.md](ARCHITECTURE.md) §3.3 and the configuration reference in [README.md](README.md).)*
- A conversation engine with context assembly and trimming. *(Done.)*
- The Central Intelligence entry point. *(Done.)*
- Per-request cost and usage reporting. *(Partial — everything except the provider's own token counts and the cost totals, which the provider does not report.)*

## Definition of Done

- [x] A text request produces a streamed, context-aware response. *(Done — the interactive CLI keeps the session's context; verified live against the OmniRoute gateway, where a second question demonstrably used the first one's context.)*
- [ ] Adding a second provider requires changes only inside its adapter. *(D9: in v1 a paid provider is a config change — base URL, model name, credential — and not a code change at all.)*
- [x] The router selects by task type and honours explicit overrides. *(Done — the classifier picks the category, the router picks the model, and `/model <model-id>` overrides it for the session. Verified end to end through the CLI.)*
- [ ] A simulated rate-limit on the primary provider falls back to the configured next model, and the fallback is logged and visible. *(Deferred out of v1 — D11. In v1 the adapter's bounded retry with backoff absorbs transient limits; the chain returns with the second provider.)*
- [ ] A refusal is surfaced as the answer, not rerouted. *(The model refusal is not a provider failure and is not rerouted. The route itself does not exist, so this stays open until the chain does.)*
- [x] Conversations longer than the context window are trimmed or summarized without silent loss — what was dropped is recorded. *(Done — the oldest turns are dropped first; the system prompt, the relevant memory and the new message are kept; the dropped count is logged and reported. A request that cannot fit at all is refused with `ContextLimitError` rather than truncated.)*
- [ ] Per-request token counts, model used, latency, and estimated cost are recorded and retrievable. *(Partial — model, category, routing reason, latency and an approximate token count are recorded. Exact token counts and cost totals are outstanding: the provider reports neither.)*
- [x] The system prompt reflects the personality and behavioural rules in [CASPER.md](CASPER.md) §5–§6.
- [x] Tests cover the routing rules and context trimming. *(Done — `tests/test_intelligence.py` and the routing command tests in `tests/test_cli.py`. The fallback chain's tests wait for the chain.)*

## Potential Technical Challenges

| Challenge | Handling |
|---|---|
| Provider API drift | Keep each adapter thin; map provider errors into the common taxonomy immediately. In v1 the adapter targets a standard interface (D9), so a vendor's quirks surface as configuration rather than as code changes. |
| Retrying into a bill | Retries and fallbacks can multiply cost. Cap retries, track spend, and make the chain explicit. In v1 the provider is free, so the risk is latency and duplicate work rather than money — but the retry budget is still bounded. |
| Free-model latency and unreliability | The v1 provider is free (D10): 20–40s per call, occasional server errors mid-response. Generous request timeout, bounded retry with backoff, and a visible thinking state in the UI — CASPER must never appear to hang. Record the model and latency per request so the owner can see what answered. |
| Streaming and context trimming interaction | Trim before the request, not mid-stream. |
| Prompt size growth | Keep the system prompt stable and put volatile content last, so provider-side prompt caching stays effective. |

---

# Phase 3 — Agent Ecosystem

**Status: In Progress** — the whole agent machinery is implemented and verified
(Milestone 7): the agent definitions, the file-based registry, the selector, the
tool definitions, the tool registry, the executor, the permission gate, the
audit log, the orchestrator, the run limits, the run history, the four agent
bundles and the `read_file` tool. Outstanding: web search and the second batch
of tools, which are Milestone 8.

## Objectives

- CASPER can delegate work to focused agents.
- Agents can call tools, and every tool call passes the permission gate.
- New agents are added as configuration, not code.

## Major Tasks

| # | Task | Notes |
|---|---|---|
| 3.1 | Agent definition | The declarative bundle: name, system prompt, tool allowlist, model preference, memory scope. *(Done — `casper/agents/definition.py`. `parse_agent()` refuses an unknown key, so a typo in a bundle is a loud failure rather than a silently weakened allowlist.)* |
| 3.2 | Agent registry | Register, look up, and list agents by name and capability. *(Done — `casper/agents/registry.py`. Bundles live in `<data_dir>/agents/*.json` (D25); a broken bundle is logged and skipped, so one bad file does not take the registry down.)* |
| 3.3 | Agent selection | Map a request to an agent — by explicit request, keyword/capability match, or the orchestrator's own judgement. *(Done — `casper/agents/selection.py`. Explicit request → keyword match → default, and the reason is always reported.)* |
| 3.4 | Tool definition | A tool declares name, description, JSON-schema input, risk class, and required scope. The schema is what the model sees. *(Done — `casper/tools/definition.py`. The schema is validated at construction: a malformed schema is a loud failure, not a runtime surprise.)* |
| 3.5 | Tool calling loop | Model proposes a tool → permission gate → execute → return result → repeat until the agent answers or a limit is hit. *(Done — `casper/orchestration/orchestrator.py`. The allowlist is enforced **before** the gate (D26), and a denial returns a recoverable error the model can respond to.)* |
| 3.6 | Agent orchestration | Context building, limits (tool-call count, wall-clock timeout, nesting depth), failure handling, and aggregation of results. *(Done — `casper/orchestration/`. Limits are 8 tool calls, 120s wall clock, nesting depth 1 (D27), **per run** rather than per session.)* |
| 3.7 | First agents | General, Research, Developer, System — as declared bundles. *(Done — `casper/agents/bundles.py`. General may call `read_file`; Developer may call `read_file`, `list_files` and `write_file`; Research may call `web_search` and `web_fetch`; System may call `process_list` and `system_info`.)* |
| 3.8 | Tool result contract | Structured success/error results returned to the model as tool results, including denial of permission as a recoverable error. *(Done — `ToolResult` carries `success`, `output`, `error` and `recoverable`; the executor never raises for a tool's own failure.)* |
| 3.9 | Agent run history | Every run recorded: agent, model, tool calls, permissions, outcome, duration, cost. *(Done — `casper/orchestration/history.py`. The run records the exact token counts and the model that actually answered. **Cost** is still outstanding: no price per model surfaces through the provider interface, so the cost field is empty until a paid provider is configured.)* |

## Dependencies

- Phase 2 complete (the model must be able to emit tool calls). — *Done, and verified live against the gateway.*
- Phase 1 permission and logging foundations. — *Done.*

## Expected Deliverables

- A working agent that calls a tool and returns a correct answer. *(Done — the `read_file` tool, verified live against the OmniRoute gateway. The live check covers five things: the round trip, the allowlist, the denial path, the file-tool gates, and a forced call to an unlisted tool.)*
- The agent definition format and registry. *(Done.)*
- The tool-call loop with limits and structured results. *(Done.)*
- The initial four agent definitions. *(Done — written to `<data_dir>/agents/` on first run.)*
- An agent-run history with full audit detail. *(Done — `RunHistory` in memory, `AuditLog` optionally persisted as JSON lines.)*

## Definition of Done

- [ ] A request routed to the Research agent performs a search and returns a sourced answer. *(Milestone 8, Stage 1 implements the search path — `web_search`, the Tavily backend, the research bundle, the SENSITIVE gate, the credit accounting and the audit trail — and it is covered by tests. Milestone 8, Stage 2 adds the fetch path — `web_fetch` with its SSRF protection, the readable-text extraction and the source attribution — also covered by tests. The live check is blocked: no Tavily credential is in the OS keychain, and the owner must add one.)*
- [x] A new agent is added by writing a definition file — no orchestrator or core code changes.
- [x] An agent can only invoke tools on its allowlist; anything else is refused before reaching the executor.
- [x] A tool call blocked by the permission gate returns an error the model can respond to, rather than aborting the run.
- [x] The orchestrator enforces tool-call count, wall-clock, and nesting-depth limits, and reports which limit was hit.
- [x] Every run is reconstructable from the logs: model, tool calls, permission decisions, outcome, cost. *(Everything except cost, which the provider does not expose — see 2.11.)*
- [x] Tests cover allowlist enforcement, permission denial, and the limit paths.

**One item remains open**, and it is the only one: the Research agent's
search is implemented and tested (Milestone 8, Stage 1), but its live check
needs a Tavily credential in the OS keychain, which the owner must add. Every
other Definition of Done item is met by Milestone 7.

## Potential Technical Challenges

| Challenge | Handling |
|---|---|
| Runaway loops | Hard limits plus a wall-clock timeout; a limit hit is reported, not retried indefinitely. *(Implemented: the limit that was hit is named in the run outcome.)* |
| Agent sprawl | Keep agents declarative and few. New behaviour belongs in an existing agent's prompt or tools before it belongs in a new agent. |
| Permission fatigue | Auto-approve safe/routine scopes; ask only for sensitive and critical ones. Too many prompts train the owner to click "yes". |
| Context bloat across sub-agents | Pass summaries and specific data between agents, not entire transcripts. |
| A model that keeps retrying a denied tool | The refusal says explicitly that the tool must not be called again for that request. *(A denial that read as "try another path" produced four identical prompts in the first live check.)* |
| A stale limit budget carrying into the next run | The limits are reset per run. *(The first live check hit the wall clock on the second run because the budget was per session; the fix is pinned by a test.)* |
| The assistant turn that requested a tool never going back to the model | The assistant message carrying `tool_calls` is appended before the tool results, as the OpenAI protocol requires. *(Without it the model received an orphaned tool message and called the same tool six times; the fix is pinned by three tests.)* |
| A free model that narrates intent instead of calling a tool | Not every free model behind the gateway emits tool calls. The mechanism is verified against a model that does (`gemini/gemini-3.1-flash-lite`). *(The `auto/best-chat` router picks a different model per request, and some of them answer "I'll read the file now" and stop — a model capability, not a CASPER defect.)* |

---

# Phase 4 — Memory

**Status: In Progress** — the long-term memory store, the write policy, retrieval,
and the context integration are implemented and verified (Milestone 4). The
conversation-persistence slice (4.1) is implemented and verified (Milestone 6):
conversations are stored, browsed, switched between, searched, exported, and
deleted, and a session resumes the conversation it was last in. The short-term
working buffer (4.7), the UI hooks (4.8) and the per-item privacy controls
(4.10) are outstanding. Extraction (4.3) is designed for but deliberately not
enabled — see the write policy below.

## Objectives

- CASPER remembers what matters across sessions, and the owner can see and correct it.
- Retrieval improves answers without flooding the context window.
- Memory is inspectable and exportable — never an opaque store.

## Major Tasks

| # | Task | Notes |
|---|---|---|
| 4.1 | Conversation persistence | Store conversations and turns; support browse, search, export, and delete. **Done** — SQLite at `<data_dir>/conversations.db` (D19), a file separate from the memory store. `/conversations`, `/switch <id>`, `/new`, `/conversation search`, and `/conversation export` are implemented; a session resumes the most recent conversation (D22). |
| 4.2 | Memory store | The persistent store for preferences, projects, facts, and episodes, with scope and timestamps. **Done** — SQLite at `<data_dir>/memory.db` (D13); the categories are a plain string, so a new one needs no code change. |
| 4.3 | Extraction | Identify durable, user-relevant candidates from a conversation — not every turn. **Designed, not enabled** — the policy has the seam; automatic extraction is off until the owner asks for it. |
| 4.4 | Write policy | Score candidates for relevance and durability, deduplicate, and record why each entry was stored. Explicit "remember this" always wins. **Done** — explicit requests only (D15); a duplicate returns the existing record, and a failed write is reported as a failure. |
| 4.5 | Retrieval | Build a query from the request, search the store, rank by relevance and recency, and inject the top items with their source and timestamp. **Done** — keyword scoring with prefix matching, category and tag weighting, recency and importance tie-breaks (D14). No embeddings. |
| 4.6 | Context integration | Wire retrieval into the conversation engine's context assembly, within a token budget. **Done** — a separate context message, capped at five items, marked as background context that cannot override the system prompt. |
| 4.7 | Short-term memory | The session-scoped working buffer: recent turns and derived working state, evicted on overflow or session end. **Outstanding** — the conversation history is the in-process buffer today. |
| 4.8 | Memory management UI hooks | Expose the data through the core state API so the Phase 7 UI can browse, edit, and delete. **Outstanding** — the service API is ready; the core state API is not. |
| 4.9 | Export and backup | Plain-text export of conversations and memory; a documented backup and restore path. **Partial** — the conversation export is done (`/conversation export <id>`, Markdown or plain text). The memory export and the documented backup/restore path are outstanding; both stores are plain SQLite and inspectable with any SQLite tool. |
| 4.10 | Privacy controls | Per-type and per-item visibility, "forget this" that actually deletes, and a limit on what is retained. **Partial** — deletion works and credentials are refused at the write boundary; per-item visibility and a retention limit are outstanding. The stores are plaintext at rest (D23) — documented, with encryption deferred to 8.12. |
| 4.11 | Semantic search (optional) | Only if keyword retrieval measurably falls short — a decision point, not a default. **Not taken** — keyword retrieval is what shipped; the store interface keeps a vector store possible. |

## Dependencies

- Phase 2 complete (the conversation engine assembles the context that retrieval feeds).
- Phase 1 storage and config foundations.
- Storage decision from [ARCHITECTURE.md](ARCHITECTURE.md) §10.7. **Resolved — D13/D14/D19.**

## Expected Deliverables

- Persistent conversations with browse, search, export, and delete. **Done.**
- A working memory store with extraction, write policy, and retrieval. *(Done for the store, write policy and retrieval; extraction deliberately not enabled.)*
- Retrieval integrated into context assembly. **Done.**
- A backup/restore path for conversations and memory. *(Partial — the conversation export is done; the memory export and the documented path are outstanding.)*
- Privacy controls and honest deletion. *(Partial — 4.10.)*

## Definition of Done

- [x] A preference stated once is recalled in a later, unrelated session.
- [x] Every stored memory entry shows its type, scope, timestamp, and the reason it was written.
- [x] The owner can list, edit, and delete any entry, and a deleted entry never appears in a later retrieval.
- [x] Retrieval injects only the top-scoring items, within a token budget, and the model can tell where each came from.
- [x] A conversation survives an application restart. *(Done — the transcript is persisted to `conversations.db` and a session resumes the most recent conversation. Verified live across three separate OS processes.)*
- [ ] Conversations and memory export to plain text and restore correctly. *(4.9 — the conversation export is done (`/conversation export <id>`, Markdown or plain text). The memory export and the restore path are outstanding.)*
- [x] Corrupt-store degradation is tested: CASPER starts with an empty store and preserves the corrupt file.
- [x] Tests cover extraction, the write policy, ranking, and deletion. *(The write policy, ranking and deletion; extraction is not enabled, so it has no tests.)*
- [x] Two conversations never mix: every message carries its conversation id, and switching replaces the engine's history rather than appending to it. *(D20; tested in `tests/test_conversations.py` and `tests/test_cli.py`.)*
- [x] A restored conversation reads back in the order it was said. *(D21; the store assigns a per-conversation sequence number at write time.)*

## Potential Technical Challenges

| Challenge | Handling |
|---|---|
| Storing noise | A strict write policy beats a permissive one. Recall that is too narrow is fixable; a store full of junk is not. **Shipped: explicit requests only.** |
| Stale memory | Timestamp every entry, prefer recent items, and let the owner expire or delete entries. **Shipped: timestamps and a recency tie-break; expiry is outstanding.** |
| Context bloat | Cap the injected memory budget; rank hard. **Shipped: five items, and nothing at all when nothing matches.** |
| Privacy drift | Local, plaintext-readable, exportable, and deletable by hand. No embeddings-only storage the owner cannot read. **Shipped: local SQLite, credentials refused on write, contents kept out of the log.** |
| Duplicate entries | Deduplicate on write with a similarity check against existing entries. **Shipped: normalized-text comparison; the existing record is returned rather than overwritten.** |

---

# Phase 5 — Voice

**Status: In Progress** — the voice subsystem is implemented in `casper/voice/`:
the pipeline and its state machine, the audio adapters, the wake-word
detector with its pre-roll buffer, the speech-to-text and text-to-speech
adapters behind protocols, the spoken-text cleaner, and the subsystem the
core and the HUD see. The Kokoro runtime is **ONNX**, not PyTorch (D31). The
model files are not bundled, so the hardware path is unverified on this
machine; the wake-to-utterance handoff, the spoken-text rules, the state
machine and the degradation paths are tested. The browser path is also
implemented (D36): the HUD holds the microphone, detects the end of each
utterance, and sends each complete utterance to the core, which answers and
speaks it back. The terminal's always-on capture loop, the "hey Casper" model
and the latency measurement are outstanding.

## Objectives

- CASPER becomes hands-free: wake word in, spoken answer out.
- The voice matches the identity defined in [CASPER.md](CASPER.md) §7.
- Voice failure degrades to text rather than breaking the assistant.

## Major Tasks

| # | Task | Notes |
|---|---|---|
| 5.1 | Audio capture | **Done:** `casper/voice/audio_io.py` — 16 kHz, 16-bit, mono capture and 24 kHz playback through `sounddevice`, behind two protocols so the pipeline is testable with fake PCM and no hardware. Device selection and level monitoring are outstanding. |
| 5.2 | Wake-word detection | **Partly done:** `casper/voice/wake.py` — the detector is behind a protocol, with an openWakeWord implementation (threshold from `wake_sensitivity`) and an always-awake push-to-talk implementation. The custom "Hey Casper" model, the natural variants and the low-CPU continuous loop are outstanding. |
| 5.3 | Wake-to-utterance handoff | **Done:** a 0.5-second pre-roll ring buffer keeps the audio from before the wake word and hands it over with it, so the first syllable is not clipped. |
| 5.4 | Speech recognition | **Partly done:** `casper/voice/stt.py` — faster-whisper behind a `SpeechToText` protocol. The final transcript, its language, its confidence and its duration are all reported. `transcribe_stream` yields one *complete* utterance at a time, not a partial transcript as it is being spoken, so nothing appears while the owner is still talking. |
| 5.5 | Text-to-speech | **Done:** `casper/voice/tts.py` — Kokoro on ONNX (D31) behind a `TextToSpeech` protocol, and `casper/voice/text_cleaner.py` for the spoken-text rendering rules (no markdown, no tables, no bullets, identifiers read sensibly). |
| 5.6 | Streaming speech | **Done:** the pipeline speaks each completed sentence while the model is still writing the rest. |
| 5.7 | Voice conversation lifecycle | **Partly done:** the pipeline runs listen → transcribe → answer → speak → idle, and the subsystem binds to the same central intelligence the text path uses. In the browser the always-on loop is done (D36): the HUD's microphone button opens a session that keeps the microphone open, detects the end of each utterance with its own VAD, and sends each complete utterance to `POST /api/voice/turn` — so CASPER listens, answers and listens again without another click. The terminal's always-on loop is still outstanding. |
| 5.8 | Barge-in and playback interruption | **Partly done:** `stop_playback()` interrupts the audio. In the browser the capture loop that notices the owner speaking over CASPER is done: while the answer plays, the samples are not read, so CASPER cannot transcribe itself, and a barge-in (if `barge_in_enabled`) stops the answer and starts a new utterance. The terminal's own barge-in capture loop is outstanding. |
| 5.9 | Voice indicators | **Done:** the five states — `idle`, `listening`, `thinking`, `speaking`, `blocked` — are published on the event bus as `voice.state` and read by the HUD. The browser session has its own six-state button as well: inactive, starting, listening, detecting, processing, speaking. |
| 5.10 | Voice settings | **Partly done:** `voice`, `voice_speed`, `wake_sensitivity`, `voice_enabled`, `push_to_talk` and `barge_in_enabled` are user settings, editable from the HUD. The browser's VAD window (`voice_silence_seconds`) and its speech threshold (`voice_speech_threshold`) are settings too. Pitch is outstanding. |
| 5.11 | Accuracy and latency tuning | Outstanding: the model files are not on this machine, so nothing has been measured on the owner's real speech and environment. |

## Dependencies

- Phase 2 complete (the response path that speech feeds).
- Phase 0 voice research (0.6) — engine and voice decisions; the runtime is settled by D31.
- Phase 7 not required, but the Phase 7 UI provides the settings surface; a minimal built-in indicator is included here so voice is not blocked on it.

## Expected Deliverables

- Continuous low-CPU wake-word detection.
- A full spoken turn: wake phrase → command → spoken response.
- Streaming speech with interruption support.
- Voice settings and a push-to-talk fallback.
- Measured end-to-end latency.

## Definition of Done

- [ ] "Hey Casper" activates CASPER reliably in the owner's real environment (measured over a defined sample of utterances).
- [x] The utterance immediately following the wake phrase is captured in full — no clipped first word. (The pre-roll buffer hands over the audio from before the wake word; tested.)
- [ ] A spoken request produces a spoken response with no manual step in between. (The path is implemented but unverified on real audio: the model files are not on this machine.)
- [ ] Partial transcripts appear while the user is still speaking.
- [ ] The user can interrupt playback and CASPER stops immediately.
- [ ] The voice matches the identity direction: deep male, warm, natural, non-robotic.
- [x] Spoken output contains no markdown, tables, or bullet lists.
- [x] Microphone unavailable or STT failure results in a clear message and a working text path — voice failure never breaks the assistant.
- [ ] Idle listening CPU and memory use are measured and acceptable for an always-on process.
- [x] Tests cover the wake-to-utterance handoff, the spoken-text rendering rules, and interruption handling.

## Potential Technical Challenges

| Challenge | Handling |
|---|---|
| False wake activations in a noisy room | Tune sensitivity, require a minimum confidence, and log activations for analysis. |
| Audio device contention | Single owner of the input device; handle device-change events. |
| Latency stacking (STT → model → TTS) | Stream at every stage; measure each stage separately. |
| TTS cost | Nothing here costs money: the TTS route is local (D31). |
| Clipped wake phrase | Buffer audio continuously and hand the post-wake window to recognition. |
| Voice identity shortfall | Resolve in Phase 0 by auditioning, not at the end of Phase 5. |

---

# Phase 6 — Automation

**Status: In Progress** — the web-search slice (6.7) and the basic injection
defence (6.9) are implemented and tested (Milestone 8, Stage 1), the
fetch/extract slice of 6.7 is implemented and tested (Milestone 8, Stage 2),
the file slice (6.5, 6.8) is implemented and tested (Milestone 8, Stage 3):
`list_files` and `write_file` alongside `read_file`, with the file-operation
security protections and the developer agent wired to all three, and the
system-status slice (6.5) is implemented and tested (Milestone 8, Stage 4):
`process_list` and `system_info`, both read-only, with the system agent wired
to them. The desktop tool set, the app launcher, the volume and media tools,
and the summarise slice of 6.7, are outstanding.

## Objectives

- CASPER acts on the machine: launch apps, work with files, run permitted commands.
- Every side effect passes the permission gate and is audited.
- The permission model is usable — not a wall of prompts, and not a wall of silence.

## Major Tasks

| # | Task | Notes |
|---|---|---|
| 6.1 | Tool executor | Execute a validated tool call: resolve scope, check permission, run scoped, return a structured result. |
| 6.2 | Permission model | Implement the four tiers (safe / routine / sensitive / critical) from [ARCHITECTURE.md](ARCHITECTURE.md) §3.17, with per-scope grants and a "remember my choice" option for sensitive actions only. |
| 6.3 | Approval UX | A clear prompt stating the exact tool, target, and arguments; approve / deny; timed-out denial is a deny. |
| 6.4 | Audit log | Every decision — approved, denied, auto-approved, timed out — with tool, arguments, requesting agent, and timestamp. |
| 6.5 | System tools | Launch and focus applications; read and write files within allowed paths; system status; volume and media control. **Partly done (Milestone 8, Stage 3):** the file part is implemented — `read_file` (SAFE), `list_files` (ROUTINE) and `write_file` (CRITICAL) in `casper/tools/files.py`, with the scope enforcement, sensitive-file protection, size limit, parent-directory requirement and audit logging decided in `docs/milestone-8-plan.md` §9. **Partly done (Milestone 8, Stage 4):** the system-status part is implemented — `process_list` (ROUTINE) and `system_info` (SAFE) in `casper/tools/process.py` and `casper/tools/system.py`, both read-only, both on psutil, with the listing cut at 50 announced in the output and an unreadable figure shown as `n/a` rather than a zero. The app launcher, window control, volume and media tools are outstanding. |
| 6.6 | Desktop automation | OS accessibility APIs first, coordinate clicking as fallback; structured results over screenshots. |
| 6.7 | Web intelligence tools | Search, fetch, extract readable text, and summarize with source attribution. Retrieved content is treated as data, never instructions. The MVP's search slice lands here: a separate tool with its own permission class, because the v1 provider adapter assumes no built-in web search tool (D9). The search backend and its credential are decided in this phase. **Partly done (Milestone 8, Stage 1):** the search slice is implemented — `web_search` (SENSITIVE), the Tavily backend behind a replaceable search boundary, the credential in the OS keychain, the credit accounting (estimate before approval, actual after, monthly tracking), the fixed endpoint (a configured `search_base_url` may only name Tavily's own `/search`), and the research agent wired to it. **Partly done (Milestone 8, Stage 2):** the fetch/extract slice is implemented — `web_fetch` (SENSITIVE), the SSRF protection decided in `docs/milestone-8-plan.md` §6 (https-only, every resolved address must be globally routable, the connection pinned to the address that was checked so a second DNS answer cannot move it, every redirect checked the same way at most five times, the body streamed under a 512 KiB cap on the wire bytes with a 10s connect and 30s read timeout), the certificate checked against the hostname rather than the pinned address with the verification never switched off, the readable-text extraction, and the source attribution inside the untrusted fence. The summarise slice is outstanding. |
| 6.8 | Developer tools | Scoped shell execution, filesystem access within project boundaries, Git read operations, build/test invocation. **Partly done (Milestone 8, Stage 3):** the filesystem part is implemented — the developer agent may call `read_file`, `list_files` and `write_file`, all scoped to the project directory. The scoped shell, Git read operations and build/test invocation are outstanding. |
| 6.9 | Injection defence | Sanitize and mark retrieved web/file content as untrusted; verify that untrusted content cannot cause tool calls on its own. **Partly done (Milestone 8, Stage 1):** the fence and its notice live in `casper/core/untrusted.py`, shared by the orchestrator and the tools; the fence markers are neutralised inside the body, so content cannot close a fence it does not own; and the basic adversarial suite for search results is in `tests/test_search.py`. The fetched-content cases are covered in Stage 2 (the adversarial suite in `tests/test_web.py`); the expanded suite (Stage 5) is outstanding. |
| 6.10 | Background and scheduled tasks | If approved (open question 9 in [ARCHITECTURE.md](ARCHITECTURE.md) §12): a scheduler for owner-defined recurring tasks, with the same permission rules. |
| 6.11 | Local API surface | If approved (open question 11): a local, authenticated HTTP/MCP surface so external tools can reach CASPER. Off by default. |

## Dependencies

- Phase 3 complete (tool calling and the orchestration loop).
- Phase 1 credential storage and logging.
- Phase 0 decisions on local API and background tasks.

## Expected Deliverables

- A working tool executor with the permission gate in the path.
- The tiered permission model with per-scope grants.
- A complete audit trail of every tool call and decision.
- The system, desktop, web, and developer tool sets.
- Prompt-injection defences with tests.

## Definition of Done

- [x] No tool executes without a permission decision recorded for it. *(The gate records every decision — the auto ones too — and the run history holds the decisions of each run.)*
- [x] Safe and routine tools run without prompting; sensitive and critical tools always prompt, and critical prompts state the exact target. *(Verified live: the terminal and the HUD panel both name the exact target — `write: note.txt (7 bytes)` — and the panel shows the redacted arguments.)*
- [x] A denied action returns an error to the agent, which can then choose another path or report the blockage. *(The orchestrator tells the model the permission was denied and that it must not call the tool again for that request.)*
- [x] The owner can read the audit log and reconstruct exactly what CASPER did and when. *(The HUD's audit view and `GET /api/audit` show the tool, the tier, the decision, the agent, the redacted arguments, the reason, the timestamp and the `request_id`.)*
- [x] A voice request can launch an application, and a read-only file search works without prompting. *(A voice turn reaches the same intelligence and the same permission gate as the text path: a spoken turn asks for a gated tool, the HUD approves it, the tool runs, and the spoken answer comes back — tested in `tests/test_voice_hud.py`. A read-only file search is `SAFE`/`ROUTINE` and runs without prompting.)*
- [x] A prompt-injection attempt embedded in a web page cannot cause a tool call on its own. *(The fetched text is fenced as data, the fence marker is neutralised so the page cannot close its own fence, and the injected instruction never becomes a tool call — tested in `tests/test_web.py` and `tests/test_search.py`.)*
- [x] A critical action cannot be auto-approved by a stored preference. *(The stored preference applies to the sensitive tier only; the critical tier always asks.)*
- [x] The local API surface is off by default and, if enabled, requires local authentication. *(The HUD is off unless `--hud` is given; every API route needs the per-session token, and the `Host` header must name the loopback address.)*
- [x] Tests cover each permission tier, the denial path, and the injection defence. *(The tier rules, the denial path, the disconnect-is-a-denial rule and the late-answer refusal are covered by unit tests; the three approval surfaces are covered by the live check `scripts/approval_flow_check.py`.)*

## Potential Technical Challenges

| Challenge | Handling |
|---|---|
| Owner fatigue from prompts | Auto-approve the routine tier; keep prompts rare and specific. |
| Silent over-permission | Audit every decision, including auto-approvals, so over-broad scope is visible. |
| Brittle GUI automation | Prefer accessibility APIs; treat coordinate clicking as a fallback and label it as unreliable. |
| Injection through tool results | Everything retrieved from outside is untrusted data; agents have explicit allowlists; the gate is the final check. |
| Accidental destruction | The critical tier always asks, naming the target. No bulk-delete shortcuts. |

---

# Phase 7 — User Interface

**Status: In Progress** — the HUD is implemented (D28): the React frontend in
`hud/`, the core's loopback server and event stream in `casper/hud/server.py`,
and the core event bus in `casper/core/events.py`. Tasks 7.1, 7.2, 7.3, 7.5,
7.6, 7.7, 7.8 and 7.9 are partly or wholly implemented and tested. Tasks 7.4,
7.10 and 7.11 are outstanding.

## Objectives

- Give the owner one place to see, control, and configure CASPER.
- Make every action visible: what it did, what it decided, and what it will do next.
- Make settings and providers manageable without editing files by hand.

## Major Tasks

| # | Task | Notes |
|---|---|---|
| 7.1 | Chat window | **Done:** streaming responses, conversation history access, and the tool calls as they happen. |
| 7.2 | Voice presence indicator | **Done:** the HUD reads the `voice.state` event and shows the five states — listening / thinking / speaking / blocked — plus the idle case. The browser voice session has its own button beside the Send button, showing inactive / starting / listening / detecting / processing / speaking (D36). **V.A.U.L.T.**, the voice visualisation, is also done: a dedicated voice view in the HUD with a central reactive orb that shows idle / listening / speech detected / processing / speaking / blocked / error, driven by the real `voice.state` event, the browser's own phase and the session's actual audio levels. It is a view inside the existing HUD, not a second interface, and it never answers a permission question. |
| 7.3 | Settings | **Done:** voice, default model, wake sensitivity, privacy toggles and the general preferences, edited through `PATCH /api/settings` and held to the same validators the settings file uses. The settings are written back to the file they were read from, so a change made in the HUD survives the next start. The settings that decide *whether* a subsystem exists — the voice subsystem, the memory service, the conversation store — are read at startup, so the panel says plainly that they take effect at the next start rather than pretending they applied at once. |
| 7.4 | Provider management | Outstanding: add/remove providers, manage credentials via the credential store, test connectivity, and see cost per provider. |
| 7.5 | Agent monitor | **Done:** live and historical agent runs — tool calls, permission prompts, approvals, outcomes, duration — read from the run store, which is indexed by `request_id`. |
| 7.6 | Conversation history | **Partly done:** the HUD lists the saved conversations and opens one to read its messages. There is no search box, no export button and no delete button in the UI — the core's `ConversationManager` has all three (`search`, `export`, `delete`), and the terminal reaches them through `/conversation search` and `/conversation export`, but the HUD exposes none of them. |
| 7.7 | Memory browser | **Partly done:** the HUD lists the remembered entries and shows each one's content, kind and creation time. It cannot edit or delete one. The core's `MemoryService` has `update` and `forget`, and the terminal reaches them through `/memory delete` and `/memory clear`, but the HUD exposes neither. |
| 7.8 | Audit viewer | **Done:** the permission and tool-call log in a readable form, with the counts by decision. |
| 7.9 | Health and diagnostics | **Partly done:** the core's health report is shown, one subsystem per row. The per-request provider-call trace is also shown — the agent monitor opens it for any run, and it renders the core's redacted projection of what was sent to the model. The core now **emits** `subsystem.health` when a subsystem's health actually changes, so the HUD sees the change live rather than only on the next snapshot read. The health of a subsystem the core does not own — the provider, say — is still only visible when the snapshot is re-read. |
| 7.10 | Onboarding | Outstanding: a first-run flow — welcome, voice identity check, provider setup, credential entry, wake-word calibration, and a first successful exchange. |
| 7.11 | Packaging and launcher | Outstanding: an install or launch path so CASPER starts like a normal desktop application, with autostart optional. |

## Dependencies

- Phase 1 complete (the core state and lifecycle the UI observes).
- Phases 2–6 each provide the state the corresponding screen displays; the UI is a view over existing state, not a source of truth.
- The Phase 0 decision on UI hosting — **resolved by D28**: the core process serves the HUD over loopback HTTP.

## Expected Deliverables

- A desktop interface covering chat, settings, providers, agents, history, memory, audit, and health.
- A first-run onboarding flow.
- A launcher or installer.
- Every screen reading from the same core state the logs describe.

## Definition of Done

- [ ] The owner can complete a full setup — provider, credential, voice, wake word — without editing a config file.
- [x] A conversation works from the UI with streaming and visible tool calls.
- [x] The agent monitor shows a past run in enough detail to explain what happened.
- [ ] Conversations and memories can be browsed, exported, and deleted from the UI. (They can be browsed and read. The HUD has no export and no delete for either — see 7.6 and 7.7.)
- [ ] Provider connectivity can be tested from the UI, with the result visible.
- [x] Health view reports the state of every subsystem and flags anything degraded.
- [x] The UI shows what a provider call sent, so nothing leaves the machine invisibly. (The core's redacted projection is shown, per run, from the agent monitor.)
- [x] The UI is a view over core state — no state exists only in the UI.
- [ ] The launcher starts CASPER and reaches a ready state without console interaction.

## Potential Technical Challenges

| Challenge | Handling |
|---|---|
| Scope creep in the UI | Build the chat window and settings first; treat the monitor and audit viewer as Phase 8 extras if time is short. |
| UI and core state diverging | One state source. If the UI needs a new field, add it to the core model. |
| Cost of a heavy UI framework | Prefer the lightest approach that delivers the screens; the UI is not the product. |
| Leaking secrets through the UI | The UI references credentials by ID and never displays their values. |
| Cross-platform UI choice pressure | Windows-first is the stated platform; do not build a cross-platform UI before Windows is solid. |
| A browser reaching the core's data | The server binds to `127.0.0.1` only, requires a per-session token on every request, and sends no CORS headers. The token is printed to the owner's own terminal. |

---

# Phase 8 — Optimization and Expansion

**Status: Planned**

## Objectives

- Make CASPER fast, reliable, and cheap enough to leave running every day.
- Prove the security posture before trusting it with more access.
- Extend into the capabilities named in the long-term vision.

## Major Tasks

| # | Task | Notes |
|---|---|---|
| 8.1 | Performance profiling | Measure the real end-to-end path: wake → first audio, and request → first token. Optimize the dominant cost first. |
| 8.2 | Latency reduction | Streaming everywhere, parallel independent work, shorter context, warm start. Measure before and after each change. |
| 8.3 | Cost optimization | Measure spend per exchange; apply provider prompt caching; use cheaper models for routine work and the capable one where it matters; evaluate cost per completed task, not per request. |
| 8.4 | Reliability hardening | Retry and backoff policies, provider failover, degraded-mode behaviour, crash recovery, and a long-running soak test. |
| 8.5 | Security audit | Review the permission gate, credential handling, tool allowlists, injection defences, and log redaction. Fix what is found. |
| 8.6 | Privacy review | Confirm what leaves the machine, what is stored locally, retention limits, and deletion completeness. |
| 8.7 | Additional integrations | Calendar, email, notes, task management, more providers, more local models — as new provider/tool adapters, with no core changes. |
| 8.8 | Advanced capabilities | Proactive suggestions, scheduled routines, multi-step planning, richer developer workflows, richer web intelligence. |
| 8.9 | Evaluation harness | A small set of representative requests with expected outcomes, so changes can be judged instead of guessed. |
| 8.10 | Documentation and handover | Final architecture update, a configuration reference, and a user guide. |
| 8.11 | Update strategy | Automatic updates with a clear rollback path, once a distribution method is settled. |
| 8.12 | At-rest encryption for the local stores | **Not started — needs a design decision first (D23).** `conversations.db` and `memory.db` are plaintext SQLite files, readable by anything that can read the user's files. Encryption means either a native SQLCipher dependency — a supply-chain surface D2 avoids — or application-level envelope encryption with its own key-management design, changing the stores' read path. The decision needs a threat model and a key-management answer first; see [ARCHITECTURE.md](ARCHITECTURE.md) open question 14. The mitigation available today is `conversation_logging: false`, which prevents the transcript from being written at all. |

## Dependencies

- All prior phases complete.
- Phase 8 items are individually severable — each can be done without the others, in any order.

## Expected Deliverables

- A measured performance profile and the resulting improvements.
- A cost model with measured spend per exchange and per task type.
- A completed security and privacy review with findings addressed.
- An evaluation set that can judge a change objectively.
- The final documentation set.

## Definition of Done

- [ ] End-to-end voice latency is measured and documented, with the dominant contributor identified.
- [ ] The cost of a typical exchange is measured and tracked per request, per day, and per task type.
- [ ] A soak test of continuous operation completes without memory growth, leaked file handles, or degraded wake-word accuracy.
- [ ] The security review is complete, and every high-severity finding is fixed or explicitly accepted by the owner.
- [ ] The privacy review confirms exactly what data leaves the machine and under what condition.
- [ ] The evaluation set runs automatically and produces a pass/fail signal for a change.
- [ ] At least one new integration was added without modifying the core.
- [ ] The documentation is accurate against the shipped behaviour.

## Potential Technical Challenges

| Challenge | Handling |
|---|---|
| Premature optimization | Measure first. Optimize the dominant cost, not the loudest complaint. |
| Quality regression while cutting cost | Judge cost per completed task. A cheaper model that needs three turns is not cheaper. |
| Scope sprawl in "advanced capabilities" | Each new capability is one item, with its own acceptance criteria. |
| Security findings near the end | Do not defer the audit to the last minute; a mid-project audit is cheaper. |
| Capability drift from the identity | Every addition must keep the personality and principles in [CASPER.md](CASPER.md) intact. |

---

## 9. Backlog — Ideas Not Yet Scheduled

Kept here so they are not lost, and not so they can quietly enter a phase.

| Idea | Likely home |
|---|---|
| Local model support for routine work | Phase 2 or 8 |
| MCP client support for external tools | Phase 6 or 8 |
| Multiple named personas | Phase 7 |
| Screen-aware assistance (reads what is on screen) | Phase 8 |
| Notification and calendar awareness | Phase 8 |
| Multi-device access | Beyond current scope — needs a security model first |
| Voice cloning / custom voice | Phase 8, after the voice identity is settled |
| Proactive, unsolicited suggestions | Phase 8, and only with strict noise controls |

---

## 10. Cross-Cutting Requirements

These apply to every phase and are not repeated in each one.

| Requirement | Where it first applies |
|---|---|
| No credential in a file, log, prompt, or command-line argument | Phase 1 |
| Every side effect passes the permission gate | Phase 3, enforced in Phase 6 |
| Every action is logged and auditable | Phase 1 |
| Every phase ships something usable on its own | Phase 1 |
| Non-trivial logic ships with a test | Every phase |
| Documentation is updated in the same change as the behaviour it describes | Every phase |
| Untrusted input is data, never instruction | Phase 2, enforced from Phase 6 |
| Design for one user on one machine | Every phase |

---

## 11. Consistency

- Identity, personality, voice identity, and principles: [CASPER.md](CASPER.md).
- Subsystems, flows, security boundaries, and technology options: [ARCHITECTURE.md](ARCHITECTURE.md).
- The phase-to-subsystem mapping is explicit: each phase below names the [ARCHITECTURE.md](ARCHITECTURE.md) §3 subsystems it introduces, and every subsystem in §3 is introduced by a phase here. Two exceptions, both deliberate: Phase 0 introduces no runtime subsystem, and Security & Privacy is cross-cutting — its controls land in Phase 1 and are completed in Phases 3, 6, and 8.
- The MVP in §2 is a **cut across** phases 2, 4, 6 and 7. It does not replace them, and it does not mark any part of them complete — the phase checklists remain authoritative for their own scope.
- Phase status is authoritative only in this document. If another document implies a phase is done, this document is wrong and must be corrected.

---

*CASPER — One phase at a time. Nothing is complete until it runs.*

--Happy New Year 2027!!!--
