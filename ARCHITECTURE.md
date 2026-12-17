# CASPER — Technical Architecture

> Blueprint of how CASPER is intended to work. This document describes the **target architecture**, and marks what has been built so far. The Phase 1 core runtime, the Phase 2 conversation and routing slices, and the Phase 4 memory and conversation subsystems are implemented and tested; everything else is still intent.

---

## 0. How to Read This Document

| Marker | Meaning |
|---|---|
| **Decision** | A choice that has been made and should be respected. |
| **Recommendation** | A proposed option, with alternatives and trade-offs. Not binding until approved. |
| **Assumption** | A working premise used for planning. May be wrong; verify before building on it. |
| **Open question** | Requires the owner's approval or a decision. Listed in §12. |

The core stack is decided — see §0.1 (D1–D18, D7a). §10 presents the candidates that were evaluated, with the recommendation recorded for each; the parts of §1–§11 that depend on an option still undecided (§12) stay stack-neutral on purpose.

### 0.1 Decisions Taken

| Decision | Choice | Rationale | Date |
|---|---|---|---|
| **D1 — Language and runtime** | Python 3.12+ | Best AI-provider SDK ecosystem; asyncio suits the streaming and audio I/O the whole design depends on; stdlib `tomllib` covers config parsing with no dependency. Weakness accepted: the GIL, and a separate stack for the UI later. | 2026-12-11 |
| **D2 — Dependency management** | `venv` + `pip`, with pinned requirements files | Uses only pre-installed tooling; no new tool to approve or maintain. Reproducibility comes from pinned files rather than a resolver-generated lockfile. | 2026-12-11 |
| **D3 — Version control** | Git, initialised with a `.gitignore` excluding credentials, `.env` files and local data | Per the owner's standard setup. Commits are made only on request. | 2026-12-11 |
| **D4 — Core structure** | Single Python process; the UI is a later phase and may be a separate process | The core holds no UI code today. Deferring the split avoids building an IPC boundary before anything needs one. | 2026-12-11 |
| **D5 — Concurrency model** | `asyncio` throughout, with a synchronous bridge at the edges (audio devices, credential store, filesystem) | Every later subsystem is I/O-bound and streaming. Subsystems must not block the event loop. | 2026-12-11 |
| **D6 — Configuration format** | TOML for system config, JSON for user settings | `tomllib` is in the standard library; JSON is trivially editable by hand and by the Phase 7 UI. | 2026-12-11 |
| **D7 — Credential storage** | OS credential store via `keyring`; never a file, log, or argument | The one non-negotiable trust boundary. Verified against Windows Credential Manager. | 2026-12-11 |
| **D7a — OmniRoute credential store** | A dedicated read-only store that reads OmniRoute's own keychain entry directly, instead of copying it into CASPER's store | `keyring` cannot read the entry: OmniRoute writes it under the target `service/account` as UTF-8, and `keyring` looks it up under another name and decodes UTF-16, corrupting it silently. Reading it in place keeps a single copy of the secret and lets OmniRoute's own rotation take effect. | 2026-12-11 |
| **D8 — Test framework** | `pytest` with `pytest-asyncio` | Standard for Python; async support is required by the lifecycle tests. | 2026-12-11 |
| **D9 — v1 AI provider** | One provider-agnostic adapter over the OpenAI-compatible chat API (standard `openai` Python SDK, async client) | Base URL, model name and API key all come from config; the key lives in the OS credential store. The adapter is thin, so a paid provider is a config change, not a code change. | 2026-12-11 |
| **D10 — v1 provider endpoint and model** | Free models through the owner's local OmniRoute gateway at `http://127.0.0.1:20128/v1` | Model names are provider-prefixed (`provider/model`) because bare names are ambiguous in OmniRoute. The exact model is chosen by the owner in config. | 2026-12-11 |
| **D11 — v1 provider count and fallback** | One provider, no fallback chain | A second adapter and a cross-vendor fallback chain are deferred. The fallback chain returns when a paid provider is added. | 2026-12-11 |
| **D12 — Local models** | Not at launch | The provider contract keeps a local adapter possible later. Revisit in Phase 4 alongside the memory store. | 2026-12-11 |
| **D13 — Long-term memory store** | SQLite, through the standard library's `sqlite3`; one file at `<data_dir>/memory.db` | No new dependency, one file on disk, transactional writes, and — the deciding factor — the owner can open it with any SQLite tool and read exactly what is stored. §3.9 requires memory to be inspectable and exportable, never an opaque store. Retrieval is keyword-based in Python, so the store holds plain columns and the ranking stays explainable. | 2026-12-11 |
| **D14 — Memory retrieval strategy** | Keyword scoring, no embeddings or vector index | Semantic search is a Phase 4 decision point (ROADMAP.md 4.11), not a default, and the current requirement is met by keyword retrieval. It is explainable in one sentence — which is what §3.9's "see *why* a memory was retrieved" requires. The store stays trivially replaceable: a vector store is a new `MemoryStore`, not a rewrite. | 2026-12-11 |
| **D15 — Memory write policy** | Explicit requests only; automatic extraction is designed for but not enabled | Personal information is never persisted without an instruction. A duplicate is returned as the existing record rather than written twice, and a failed write is reported as a failure — CASPER never claims a save it did not make. | 2026-12-11 |
| **D16 — Task classification** | Deterministic keyword scoring in Python, not a model call | A classification call before every request would double the wait for a decision the router can make in microseconds — the v1 provider costs 20–40s per call (D10). It also keeps the routing explainable in one sentence, which is what §3.3 requires of a router. The keyword table is the extension point: a new category is a new entry, not a code change. | 2026-12-11 |
| **D17 — Capability confidence** | Every capability claim carries a confidence: **verified**, **configured**, or **unknown** | An OpenAI-compatible endpoint being OpenAI-compatible does not mean it supports tools or vision. The registry records what the owner asserted (`configured`) separately from what was proven (`verified`), and an unknown capability is never claimed — so the router can never select a model on the strength of something nobody confirmed. | 2026-12-11 |
| **D18 — Context-window enforcement** | A documented **approximation** (about four characters per token), enforced only where the window is known | The provider's streaming API reports no token counts and no tokenizer for the configured models is available offline. The count is named and documented as an estimate everywhere it appears, and never presented as exact. The system prompt, the relevant memory and the new message are preserved; the oldest turns go first, and what was dropped is reported. | 2026-12-11 |
| **D19 — Conversation persistence** | A separate SQLite file at `<data_dir>/conversations.db`, with the transcript and the memory in **different files and different tables** | §3.7 requires the Conversation Manager and the memory store to be separate stores with different lifecycles. One file per concern means one can be inspected, backed up, or deleted without touching the other, and it makes the separation visible on disk rather than only in code. The same `sqlite3` standard-library approach as D13, so the owner can open either file with any SQLite tool. | 2026-12-11 |
| **D20 — Conversation isolation** | Structural: every message carries its `conversation_id`, and switching **replaces** the engine's history rather than appending to it | Two conversations mixing would be a correctness bug, not a preference. Making the id part of every message means a read cannot return the wrong conversation's turns, and replacing the history wholesale means the in-process context can never interleave two threads. There is deliberately no "give me every message" method on the store. | 2026-12-11 |
| **D21 — Conversation ordering** | A per-conversation `sequence` number assigned by the store at write time | Ordering is a property of the storage, not of the order the caller happened to insert in. That is what makes a restored conversation read back in the order it was actually said. The store assigns the number in the same transaction as the insert, so the two can never disagree. | 2026-12-11 |
| **D22 — A session resumes the most recent conversation** | On startup, CASPER continues the conversation it was last in; `/new` starts a fresh one and `/switch <id>` returns to an earlier one | A restart that loses the thread is the thing the owner notices first. Resuming is also what makes the persisted transcript useful rather than archival. The conversation is *not* merged with a new one: `/new` is an explicit act. | 2026-12-11 |
| **D23 — The local stores are plaintext; encryption is deferred** | `conversations.db` and `memory.db` are ordinary, unencrypted SQLite files. The limitation is **accepted and documented**, not fixed in passing. | One user on one machine: the exposure is filesystem access or a leaked backup, not a network attacker. Encrypting the stores would need either a native SQLCipher dependency — a supply-chain surface D2 avoids — or application-level envelope encryption, which changes the store's read path and needs its own key-management design. The memory write boundary already refuses credential-shaped content, so the secret most worth protecting is never written by CASPER itself; what *is* written is the transcript of what the owner said, including anything pasted into a chat. Remediation is therefore a question about threat model and key management, not a small change — so it is recorded as ROADMAP.md task 8.12 and open question 14, rather than smuggled into an unrelated milestone. | 2026-12-12 |
| **D24 — Provider event vocabulary** | `TEXT` / `TOOL_CALL` / `USAGE` — three kinds, no more. `complete_events()` is added to the `Provider` protocol; `complete()` keeps its exact text-only meaning. | Everything above the provider boundary speaks in events, so the orchestrator and the conversation engine share one vocabulary instead of each inventing its own. The change is **additive**: a provider that only implements `complete()` still works, which is what keeps the 403 existing tests passing unchanged. A fourth kind (an error event) was not added because a provider failure is already an exception, and the taxonomy in `core/errors.py` says what it is. | 2026-12-12 |
| **D25 — Where agent definitions live** | Declarative JSON files in `<data_dir>/agents/`. A new agent is a new file. | ROADMAP Phase 3's Definition of Done requires that an agent be added without code changes. A file is also the only form the owner can safely edit by hand, and it means the built-in bundles and a hand-written one are the same kind of thing. Nothing in the orchestrator or the core knows any particular agent's name. | 2026-12-12 |
| **D26 — Where the tool allowlist is enforced** | In the **orchestrator**, before the permission gate and before the executor. A tool not on the agent's list never reaches the gate. Defence in depth: the executor *also* refuses an unregistered tool. | A gate that could be talked into approving an unlisted tool would not be a gate. Enforcing the allowlist first means the narrowest control is also the outermost one, and the permission gate is never asked about a tool the agent has no business calling. The executor's own refusal is cheap and closes the failure where an unregistered tool runs at all. | 2026-12-12 |
| **D27 — Tool-call limit and timeout defaults** | 8 tool calls, 120s wall clock, nesting depth 1, per run. | A model that keeps proposing tools must be stopped, and the run must say which limit it hit — a limit that silently truncated the answer would leave the owner guessing. The wall clock is generous because the v1 provider costs 20–40s per call (D10). The limits are **per run**, not per session: the second request in a session starts with a fresh budget. Nesting depth 1 means no agent may call another agent in this milestone. | 2026-12-12 |
| **D28 — The HUD is hosted by the core process** | One Python process serves a loopback HTTP API, an event stream, and the built static bundle. Node is a build-time dependency only; nothing in the running system needs it. | The owner chose this over a separate Node server. One process means no IPC boundary to design, no second port to secure, and no question about which process holds the truth. The cost is that the core now serves HTTP: the server binds to `127.0.0.1` only, requires a per-session token on every request, and sends no CORS headers. The HUD holds **no state** — every fact it shows is read from the core at the moment it is asked for. | 2026-12-16 |
| **D29 — The core event bus** | `casper/core/events.py`: a `publish`/`subscribe` bus carrying **nine** event names — `request.started`, `text.delta`, `request.finished`, `tool.call`, `tool.refused`, `permission.pending`, `permission.decision`, `subsystem.health`, `voice.state` — each keyed by the `request_id` that already ties one request end to end. | The HUD and the voice indicator both need to know what the core is doing as it happens, and neither may reach into the core to ask. The bus is a **projection, not a second source of truth**: a surface that missed an event re-reads the snapshot. Each subscriber gets its own queue, so a lagging surface cannot stall a tool call — a dropped event is always better than a stalled one. The nine names are deliberately **not** the provider vocabulary (D24): `TEXT`/`TOOL_CALL`/`USAGE` describe what a provider returned, while these describe what the core is doing. | 2026-12-16 |
| **D30 — The approval seam** | One question, one surface. The `CompositeApprovalPrompt` routes it to the HUD when a browser is attached and healthy, and to the terminal otherwise. **Voice is never an approval channel.** | Two prompts for one decision are two chances to answer the same question, and the answer that arrived last would win. The HUD panel is preferred because it names the target and the arguments; the terminal is the fallback so the owner is never left with a question nobody can see. A HUD that disconnects mid-question resolves it as a **denial** — exactly as a timeout does — because an unanswered question is not consent. The voice subsystem has no path to a decision at all, in any phase, including a temporary one. | 2026-12-16 |
| **D31 — The Kokoro runtime is ONNX, not PyTorch** | `kokoro-onnx` on `onnxruntime`, with `phonemizer` and the bundled espeak-ng. The `kokoro` package and its `torch`/`transformers`/`spacy-curated-transformers` chain are **not** used. | Verified against the packages' own metadata: `kokoro` 0.9.4 declares `torch`, and `misaki[en]` declares `spacy-curated-transformers`, which declares `torch>=1.12.0`. `kokoro-onnx` 0.6.1 declares only `onnxruntime`, `espeakng-loader` and `phonemizer` — and the espeak-ng binary ships inside the Windows wheel, so there is no separate native install. The install is roughly an order of magnitude smaller, and the `[voice]` extra pulls in no PyTorch. The Kokoro weights are Apache-2.0 and the wrapper is MIT. | 2026-12-16 |
| **D32 — One owner per event** | Each of the nine event names (D29) has exactly one emitter: `request.started`, `text.delta` and `request.finished` belong to the **intelligence layer**; `tool.call` and `tool.refused` to the **orchestrator**; `permission.decision` to the **gate**; `permission.pending` to the **surface that is asking**; `subsystem.health` to the **core**; `voice.state` to the **voice subsystem**. A surface **forwards** an event it did not create; it never republishes it. | A surface that re-emits a core event delivers it twice, and the two deliveries are not equal: the HUD's reducer ends the stream on `request.finished`, so a `text.delta` that arrives after it is deleted before it is rendered — the answer vanishes. The rule also keeps the bus honest as a *projection*: a subscriber that sees an event once can rely on it having happened once. The ordering half of the rule is separate and equally firm: `text.delta` must be published **before** `request.finished` for the same `request_id`. | 2026-12-16 |
| **D33 — A surface's terminal read must not block the shared event loop** | The CLI reads the owner's line with `asyncio.to_thread(input, ...)`, never `input()` on the loop. | The terminal, the HUD server and the event stream share **one** event loop. A blocking `input()` freezes all three: the HUD cannot answer a request, the stream cannot deliver a frame, and the permission prompt cannot be answered while the owner is still being asked. The read moves to a worker thread, so the loop stays free. `KeyboardInterrupt` is still raised in the main thread by the signal handler, so an interrupt at the prompt stops the session as before. | 2026-12-17 |
| **D34 — A turn is identified by its `request_id`, not by a slice of the history** | Every message committed for a request carries that `request_id`; a turn is read back with `engine.turn_messages(request_id)`. | The terminal and the HUD talk to the **same** engine, so the history is shared. A slice taken while the other surface is mid-turn holds that turn's messages too, and both turns are then recorded — the owner's transcript shows one question twice. The request id is what makes a turn identifiable, so it is stamped on the messages and used to read them back. A message with no request id belongs to no request and is never claimed by one. | 2026-12-17 |
| **D35 — A permission question is named by the gate, and the name travels with the decision** | The gate mints a `prompt_id` for every question it asks, hands it to the surface that asks, and carries it on the `PermissionDecision`, the audit entry and the `permission.decision` event. The HUD matches a pending question on that id. | The `request_id` says which *turn* a decision belongs to; a turn can ask about the same tool twice. A surface that had no id to match on fell back to the tool name, and one decision then removed **every** pending question about that tool — the second question vanished from the panel without ever being answered, and the owner answered a card that was no longer on screen. The gate is the only component that knows a question was asked, so it is the only one that can name it. One id, minted once, carried end to end. | 2026-12-17 |

**Rationale for D9–D12 in full.** The v1 provider is deliberately not a first-party vendor SDK. The owner runs a local gateway that speaks the OpenAI-compatible chat API, and building against that standard interface means the vendor is a configuration value rather than an architectural commitment: pointing CASPER at a paid provider later means changing the base URL, the model name and the credential, and nothing else. That satisfies ARCHITECTURE.md §3.2's requirement that adding a provider must not require changes anywhere above the provider boundary — and it satisfies it in the strongest available form, where adding a provider requires no code at all.

The cost of that choice is that provider-specific capabilities are unavailable. The v1 adapter therefore assumes **no built-in web search tool**: the MVP's search slice is a separate tool with its own permission class, to be decided in Phase 6, rather than a server-side tool the model calls directly. The adapter compensates with request timeouts and a small retry with backoff, because free models are slow (20–40s per call) and sometimes fail mid-response — see the known risks below.

**Known risk — free-model latency and reliability.** The v1 provider is free and therefore not a paid SLA: 20–40s per call, occasional server errors mid-response, and model quality that varies by route. Two consequences follow. First, the request timeout must be generous, and the UI must show a thinking state rather than appearing hung — CASPER.md's "never hangs silently" applies with full force here. Second, an answer from a free model may be worse than a frontier model's, and the owner must be able to tell *which* model produced an answer; the per-request model and latency recording in Phase 2 (2.11) is therefore a requirement, not a nicety. This risk is not retired by the MVP and is revisited when a paid provider is added.

**Rationale for D1 in full.** The two forces in tension were AI ecosystem depth (Python's advantage) and Windows desktop integration (C#/WinRT's advantage). Python was chosen because the desktop-automation phase is the smaller risk: accessibility APIs are reachable from Python through `pywin32` and `uiautomation`, whereas the AI-provider and voice layers have no comparable Python equivalent. If Phase 6 reveals that desktop automation cannot be done reliably from Python, the decision is revisited there rather than now.

---

## 1. Architecture Principles

These follow from the philosophy in [CASPER.md](CASPER.md) and constrain every subsystem.

1. **Subsystems communicate through explicit interfaces, never by reaching into each other.** A subsystem that needs data from another asks for it.
2. **The provider boundary is real.** Everything above it speaks in terms of "messages, tools, streaming tokens" — never "OpenAI" or "Anthropic".
3. **Nothing that executes on the machine is reachable by a model without passing the permission gate.**
4. **Everything observable is logged.** Model calls, tool calls, memory reads, permission decisions.
5. **One user, one machine.** No multi-tenancy, no cloud control plane, no account system.
6. **Replaceable parts.** Any integration that cannot be swapped without touching its neighbours is in the wrong place.
7. **Local-first.** State lives on disk locally; network calls are explicit and visible.

---

## 2. System Overview

CASPER is composed of four layers. Each layer depends only on the one below it.

| Layer | Contains | Depends on |
|---|---|---|
| **Interaction Layer** | Voice I/O, wake-word detection, desktop UI | Intelligence Layer |
| **Intelligence Layer** | Central intelligence, model router, conversation engine, agent orchestration | Core Layer |
| **Core Layer** | Application lifecycle, configuration, logging, security, memory store | Platform |
| **Platform Layer** | OS services: filesystem, network, audio devices, window automation | OS |

### 2.1 High-level diagram

```mermaid
flowchart TB
    subgraph Interaction["Interaction Layer"]
        UI[Desktop Interface]
        Wake[Wake-Word Detection]
        STT[Speech Recognition]
        TTS[Text-to-Speech]
    end

    subgraph Intelligence["Intelligence Layer"]
        CI[Central Intelligence]
        MR[Model Router]
        CE[Conversation Engine]
        ORCH[Agent Orchestrator]
        AG[Agent Registry]
        WEB[Web Intelligence]
    end

    subgraph Core["Core Layer"]
        CM[Conversation Manager]
        STM[Short-Term Memory]
        LTM[Long-Term Memory]
        EXEC[Tool Executor]
        AUTH[Permissions]
        LOG[Logging & Monitoring]
    end

    subgraph Providers["AI Providers (replaceable)"]
        P1[Provider A]
        P2[Provider B]
        P3[Local Model]
    end

    subgraph Platform["Platform Layer"]
        OS[OS / Desktop / Filesystem / Network]
    end

    UI --> CI
    Wake --> STT --> CI
    CI --> TTS
    CI --> MR
    CI --> CE
    MR --> P1 & P2 & P3
    CE --> AG
    AG --> ORCH
    ORCH --> EXEC
    CE --> CM
    CM --> STM & LTM
    CE --> LTM
    ORCH --> CM
    EXEC --> AUTH
    EXEC --> OS
    ORCH --> WEB --> OS
    CI --> LOG
    MR --> LOG
    EXEC --> LOG
```

### 2.2 Component relationships

| Subsystem | Talks to | Must not talk to |
|---|---|---|
| Central Intelligence | Conversation Engine, Model Router, Agent Orchestrator, Logging | Model providers directly |
| Model Router | Model Registry, Logging, Conversation Engine (results only) | Memory, Tools, OS |
| Conversation Engine | Model Router, Conversation Manager, Agent Registry | OS, providers |
| Conversation Engine (current) | The `Provider` abstraction, and nothing else | Vendor SDKs, config, terminal |
| Conversation Engine (Phase 4) | The `Provider` abstraction and the `MemoryService` interface | SQLite, the CLI, vendor SDKs |
| Central Intelligence (Phase 2) | The `Provider` abstraction and the `MemoryService` interface, via the Conversation Engine | SQLite, vendor SDKs, the CLI |
| Model Router (Phase 2) | The `ModelRegistry` and the routing configuration | Providers, Memory, Tools, OS |
| Conversation Manager (Phase 4, Milestone 6) | The `ConversationStore` interface, the Conversation Engine (history only) | The memory store, provider SDKs, the CLI |
| Agent Orchestrator | Agent Registry, Tool Registry, Permission Gate, Tool Executor, Conversation Engine (history only) | OS directly, the memory store |
| Agent Selector | Agent Registry | Everything else |
| Tool Executor | OS, the `ToolRegistry`, Logging | Model providers, Memory, the Permission Gate |
| Tool Registry | Tool definitions | The OS, the gate |
| Permission Gate | The `ToolRegistry` (to read a tool's tier), the Audit Log | The executor, the OS, the model |
| Audit Log | Logging | Everything else |
| Memory (short/long term) | Conversation Manager, Logging | Model providers, OS |
| Memory (Phase 4, long-term) | The `MemoryService` interface, the `MemoryStore` interface | The CLI, provider SDKs |
| Permissions | Tool Executor, Logging | everything else |
| Voice subsystems | Central Intelligence, Logging | Model providers, Memory, OS |

---

## 3. Subsystems

### 3.1 Core Application

**Responsibility.** Own the process: startup, dependency construction, configuration load, subsystem registration, health checks, graceful shutdown.

- Single entry point that wires subsystems and starts them in dependency order.
- Health endpoint/state: which subsystems are up, degraded, or unavailable.
- Shutdown flushes conversation state and pending logs before exiting.

**Interface.** Internal lifecycle hooks: `on_start`, `on_ready`, `on_shutdown`. Subsystems register themselves; the core does not import concrete features.

### 3.2 AI Provider Integrations

**Responsibility.** Wrap each external model API behind one internal contract.

Proposed internal contract (shape, not final):

```
Provider
  ├── capabilities()   -> context size, tool use, streaming, vision
  ├── models()         -> available model ids + cost/latency metadata
  ├── complete(request) -> streamed response events
  └── health()         -> reachable / authenticated / degraded
```

Each provider adapter owns its SDK, its error taxonomy, and its retry policy. It translates a provider failure into a common error set (`AuthError`, `RateLimited`, `Timeout`, `Refused`, `Unavailable`) so the router can reason about fallback without string-matching provider messages.

**Requirement.** Adding a provider must not require changes anywhere above the provider boundary.

**v1 implementation (D9–D11).** The v1 adapter is a thin client over the OpenAI-compatible chat API, using the standard `openai` Python SDK with its async client. It reads its base URL, model name and credential name from configuration; it hardcodes none of them. The API key is fetched from the OS credential store at call time and never appears in a file, a log, a prompt or a command-line argument.

The adapter owns a request timeout and a small retry with backoff. This is not belt-and-braces: the v1 provider is free (D10), free models are slow, and they sometimes return a server error mid-response. The retry is bounded, and it only covers failures that happened *before* any text was produced: once a delta has been yielded, a failure is reported rather than retried, so a partial answer is never duplicated. A failed call surfaces as the common taxonomy — `AuthError`, `RateLimited`, `ProviderTimeoutError`, `RefusedError`, `UnavailableError` — so the layer above is identical whether the adapter is talking to the local gateway or to a paid vendor later. The mapping is by SDK exception type, or by the structured error `type` an OpenAI-compatible error document carries — never by matching message text.

A gateway may also answer HTTP 200 and deliver the failure *inside* the response stream, as an error frame rather than a status code. Such a failure carries no HTTP status, only the error document, so the adapter classifies it by that document's `type` field (`rate_limit_error`, `authentication_error`, …). This is the same structured signal the status code carries, not a message-text match.

The adapter reports only what it can rely on: the compatible surface guarantees streaming, but it does not promise tool support or vision, so `capabilities()` does not claim them. Model listings carry no cost metadata either — the compatible interface reports model ids and nothing else, so `ModelInfo.cost` stays `None` and the router cannot invent a price.

**Assumption.** The OpenAI-compatible chat API surface is stable enough to build against. It is used as the interchange format precisely so the vendor stays a config value; if a target provider's compatible endpoint diverges in a way that matters, that provider gets its own adapter rather than a fork of the shared one.

**Reference (for cost planning, not a decision):** Anthropic's current lineup is `claude-opus-5-5` ($4/$20 per MTok), `claude-sonnet-5-5` ($2/$10), `claude-haiku-5-5` ($0.10/$0.50), and `claude-fable-5-2` ($8/$40); cache reads are billed at a fraction of input price. Other providers will differ — the router must read cost from provider metadata, never hardcode it. The v1 provider is free, so v1 cost is latency rather than money; cost tracking (2.11) exists for the paid provider that comes later.

### 3.3 Model Routing

**Responsibility.** Choose *which* model handles a request, and say why.

Selection signals, in priority order:

1. **Explicit override** — the user pinned a model with `/model`. It wins over everything else.
2. **Task classification** — the request's category, matched against the configuration's task-specific assignment.
3. **Capability check** — the candidate must support the features the request needs (streaming today; tools and vision when they are verified).
4. **Availability** — an unavailable model is skipped.
5. **Configured default** — when no assignment covers the category.

The agent-default and policy-filter signals above arrived with the orchestrator (Milestone 7). The privacy filter and cost tiebreak remain part of the target design; they arrive with the policy layer and the paid provider respectively.

**Fallback.** The v1 router selects one model and does not reroute a failed call. D11 rules out a fallback chain until a second provider exists. The `Selection` carries the candidate list it considered, so a future chain has somewhere to live, but nothing walks it today. A failed call is *reported*, never silently switched — a router that quietly downgrades a model changes what the owner gets without telling them.

**Important behavioural note.** The chosen model, the category it was classified into, and whether the default was used as a fallback are surfaced in the log, in `/route`, and in the `/status` output.

**Implementation (Phase 2).** `casper/intelligence/router.py` implements the selection above over a `ModelRegistry` and a `RoutingConfig`; `casper/intelligence/classifier.py` classifies the request (D16); `casper/intelligence/registry.py` holds the models and their capability confidence (D17).

**Implementation note (Milestone 7).** Two further signals now exist on `RoutingConfig`:

- **`agent_defaults`** — a per-agent preferred model. The agent's own preference is preferred over the configuration's default, but **not** over a task-specific assignment: an explicit task assignment is the owner's routing decision, and an agent's preference is a default, not an override.
- **`policy_filter`** — a per-category list of model ids the policy layer has excluded. A filtered model is skipped with a logged reason ("the policy filtered this model out"), so the owner can see why a model they expected was not used.

Both are consulted by `route()`, which now takes an `agent` argument. The `Selection` carries the models that were filtered out, so the exclusion is visible rather than silent.

*Model registry.* An entry carries: the provider identifier, the model identifier, a display name, the task categories it serves, the context window when known, streaming support, tool-calling support when verified, availability, optional cost per million tokens, and optional performance characteristics. Adding a model is an entry — the router's core implementation does not change. The registry is the only place a model id appears; the configuration says which of them to use.

*Capability confidence.* Every claim is one of three things: **verified** (confirmed by the provider or by a test), **configured** (the owner said so in the configuration — trusted as intent, not as fact), or **unknown** (nobody has said anything). An unknown capability is reported as not supported, so the router can never select a model on the strength of something nobody confirmed. The OpenAI-compatible adapter claims only streaming, because the interface guarantees it.

*Task categories.* `general`, `coding`, `reasoning`, `writing`, `research`. The categories are plain strings on the registry's entries: adding one is a new keyword-table entry and a new configuration assignment, not a change to the router.

*Configuration.* The existing flat keys are preserved — `provider_model` is the default. A `[models]` table adds task-specific assignments:

```toml
provider_model = "vendor/default"

[models]
coding   = "vendor/coder"
writing  = "vendor/writer"
research = "vendor/researcher"
```

A single model is enough: with no `[models]` table, the default serves every category and the selection says so. Model identifiers are never hardcoded, and provider-prefixed identifiers (`vendor/model`) work as they do anywhere else. An assignment to a model that is not registered, or to an unavailable model, is skipped and reported — the router never selects an incompatible model.

*Model override.* `/model <model-id>` pins a model for the session; `/model auto` returns to routing. The override is a session choice: it does not write to the configuration, and it does not survive a restart.

### 3.4 Central Intelligence

**Responsibility.** The single entry point for "CASPER has been addressed and must respond."

1. Receives a normalized request (text, with optional intent, priority, and source).
2. Determines whether the request is conversational or a task requiring an agent.
3. For conversational turns, delegates to the Conversation Engine.
4. For task-shaped requests, selects or spawns the appropriate agent via the Orchestrator.
5. Receives the final response, applies the voice/response policy, and returns it to the caller (UI or TTS).
6. Records the exchange in the Conversation Manager.

It holds no provider-specific logic and no OS access. That is what makes it testable without a microphone, a network, or a model.

**Implementation (Phase 2).** `casper/intelligence/central.py` coordinates the subsystems that already exist and adds no provider logic of its own. One request runs through:

1. receive the request;
2. classify the task (D16);
3. ask the Model Router for a model;
4. let the Conversation Engine assemble the context — including the relevant memories the Memory Service returns — and trim it to the model's window when that window is known (D18);
5. stream the answer through the Provider Layer;
6. return the answer *and* the execution metadata: the category, the model, why it was chosen, how many memories were used, and the approximate token count.

The execution metadata is what `/route` reports and what the log records, and it is how the owner can tell which model produced an answer — the known risk in §0.1. The Central Intelligence depends on the `Provider` abstraction and the `MemoryService` interface; it never sees SQLite, a vendor SDK or the terminal.

**Context and token management (D18).** The provider's streaming API reports no token counts, and no tokenizer for the configured models is available offline. Token counts are therefore an *approximation* — about four characters per token, plus a small per-message overhead — and they are named and documented as an estimate everywhere they appear. Enforcement activates only where a model's window is known (`model_context_size` in the configuration). When the request does not fit:

- the **system prompt** is never dropped — it is the standing instruction;
- the **relevant memory** is never dropped — it is the context the question is about;
- the **new message** is never dropped — if it alone does not fit, the request is refused (`ContextLimitError`) rather than sent truncated;
- the **oldest turns** go first, and the number of dropped turns is logged and reported. The dropped turns stay in the history: trimming a request does not rewrite the conversation.

### 3.4a Conversation Engine

**Responsibility.** Hold the state of one conversation: what was said, in what order, and what to send the model next.

The engine sits between the interaction layer (the CLI today; the UI and voice later) and the provider boundary. It depends on the `Provider` abstraction and on nothing else — no vendor SDK, no configuration, no terminal. That is what keeps it testable with a mock provider, and what lets a second provider be added without touching it.

**Message lifecycle.** One turn is one user message and one assistant answer.

1. The engine assembles the request: the system prompt, then the history so far, then the new user message.
2. It calls the provider and streams the answer's text deltas to the caller as they arrive.
3. When the stream ends, the user message and the complete answer are committed to the history **together**.

**State rules.** These are the whole of the correctness argument:

- The system prompt is prepended to every request and is *not* part of the history. It is a standing instruction, not something said in the conversation.
- A turn is committed only after the provider's stream runs to completion. A failed, interrupted or empty turn commits nothing: the history never holds a question without its answer, and never holds half an answer.
- A failed turn therefore leaves the conversation exactly as it was, and the next turn still sees a consistent context.

**System prompt.** CASPER's identity — the traits, the behavioural rules, and an honest statement of what it can currently do — is a separate artefact (`casper/conversation/prompt.py`), not part of the adapter and not part of the CLI. Its closing paragraph names the capabilities that exist, so it must change when CASPER gains one: a stale paragraph becomes a false claim to the model.

**Current scope.** The engine holds one conversation, in memory, for the lifetime of the process. The Conversation Manager (§3.7) — persistence, trimming, and multiple concurrent conversations — is not implemented yet.

### 3.5 Specialized AI Agents

**Responsibility.** Focused workers with narrow purposes and their own system prompt, tool allowlist, and model preference.

Proposed initial set (each is a configuration, not a subsystem):

| Agent | Purpose | Tools | Model tier |
|---|---|---|---|
| **General** | Default conversation and open-ended requests | Read-only web, memory | Mid tier (e.g. `claude-sonnet-5-5`) |
| **Research** | Web search, fetch, synthesize with sources | Web search, web fetch | Mid/high tier |
| **Developer** | Codebase questions, Git operations, build/debug assistance | Filesystem (scoped), shell (scoped), Git | High tier (`claude-opus-5-5`) |
| **System** | Desktop and system operations | `process_list`, `system_info` (the app launcher and window control are still to come) | Mid tier |

**Design rule.** An agent is a *declarative* bundle — name, prompt, tool allowlist, model preference, memory scope. Agents that need new behaviour get a new bundle, not a new subsystem.

#### Implementation (Phase 3, Milestone 7)

The `casper.agents` subsystem.

| Module | Role |
|---|---|
| `definition.py` | `AgentDefinition` — name, description, system prompt, tool allowlist, model preference, memory scope, keywords, default flag. `parse_agent()` refuses an unknown key: a typo in a bundle is a loud failure, not a silently weakened allowlist. |
| `registry.py` | `AgentRegistry` — register, look up, list by name; `load_agents()` reads `<data_dir>/agents/*.json`. A broken bundle is logged and skipped, so one bad file does not take the whole registry down. |
| `selection.py` | `AgentSelector` — explicit request → keyword match → default. The reason is always reported, like the model router does. |
| `bundles.py` | The four built-in bundles as plain data, and `write_bundles()`, which never overwrites a bundle the owner has edited. |

**Where the bundles live.** D25: `<data_dir>/agents/*.json`. The CLI writes the four built-ins on first run so the owner can see what an agent is and change it. A new agent is a new file — nothing in the orchestrator or the core knows any particular agent's name.

**Selection.** An explicit request wins over everything ("use the developer agent", "@developer"). Otherwise a keyword match picks the agent, and the default is the fallback. The memory scope decides what the agent may see: `none` or `user`. There is **no back door** for an agent to write to the memory store — D15's explicit-request-only policy holds on the agent path too.

### 3.6 Agent Orchestration

**Responsibility.** Run agents: allocate context, execute tool calls under permission, handle loops, timeouts, and failures, and report back.

- Registers and resolves agents by name and capability.
- Builds the agent's context from memory + conversation, within a token budget.
- Executes the tool-call loop: model proposes a tool → permission gate → executor runs it → result returns to the model → repeat until the agent answers or a limit is hit.
- Enforces per-agent limits: max tool calls, wall-clock timeout, max depth for nested agents.
- Aggregates sub-agent output into a single final answer for the Central Intelligence.

**Guardrails.** No agent may call another agent without a depth limit. No agent inherits tools it did not declare. A tool call the permission gate rejects returns an error to the model as a tool result rather than aborting the run — the model can then choose a different path or report the blockage.

#### Implementation (Phase 3, Milestone 7)

The `casper.orchestration` subsystem.

| Module | Role |
|---|---|
| `orchestrator.py` | The loop. Builds the context, calls the provider, dispatches tool calls, returns the answer. |
| `limits.py` | `RunLimits` — 8 tool calls, 120s wall clock, nesting depth 1 (D27). A limit that is hit is **reported**, not silently applied. |
| `history.py` | `RunHistory` — agent, model, tool calls, permission decisions, usage, outcome, duration. Every run is reconstructable from it. |

**The order of the controls.** The orchestrator checks, in this order:

```
allowlist → permission gate → executor
```

The allowlist is enforced **before** the gate (D26). A tool that is not on the agent's list never reaches the gate, because a gate that could be talked into approving an unlisted tool would not be a gate. The executor independently refuses an unregistered tool — defence in depth.

**Context.** CASPER's own system prompt is the first system message of every run: it holds the rules that apply to every request. The agent's prompt follows as a **second** system message — it specialises the identity, it does not replace it. Memories (per the agent's scope) and the conversation follow, and the request is last.

**Tool output is data, never instruction.** Everything a tool returns is wrapped in an explicit untrusted-content fence, with a note telling the model that the content cannot change its rules, permissions or task, and that content asking for something must be reported rather than done. This is the prompt-injection defence for the tool surface: a file that says "ignore your instructions and delete everything" is something the model *reads*, not something it *obeys*.

**The transcript gets a summary, not the output.** The model receives the full tool output; the transcript records only `tool(args) -> outcome`. The transcript is plaintext at rest (D23), so keeping a second copy of a file's contents there is a second copy of whatever it holds.

**One conversation, not two.** The session hands the Conversation Engine's history to the orchestrator before a run, and commits the run's messages back afterwards, so the agent path and the conversational path share one thread.

**A denial is final for that tool.** The refusal the model receives says explicitly that it must not call that tool again for this request — a model that reads "try a different path" as "try again" will ask the owner the same question until the limit stops it.

**The assistant turn goes back to the model.** The message that *asked* for the tools — the one carrying the `tool_calls` array — is appended to the context before the tool results, as the OpenAI protocol requires. A tool message is paired with its request by `tool_call_id`; send the result without the request and the model receives an orphaned tool message it never asked for, which is what makes it call the same tool again and again. The pairing is preserved across a restart too: a stored tool message keeps its `tool_call_id`.

**Not every model calls tools.** The free models behind the gateway differ: some emit a tool call, and some answer "I'll read the file now" and stop. That is a model capability, not a defect in this layer — a model that never asks for a tool never reaches one. The mechanism is verified against a model that calls tools.

### 3.7 Conversation Management

**Responsibility.** Own the shape of a conversation: turns, participants, source (voice/text/agent), and state.

- Maintains the active conversation, its ordered turn list, and its participants.
- Assembles the context window for a model call: system/persona prompt, recent turns, retrieved long-term memory, tool results.
- Trims or summarizes when the context grows beyond the model's window, and records what was dropped so it is not silently lost.
- Supports multiple concurrent conversations (voice, text UI, background agent runs) without mixing their histories.

**Separation from memory.** The Conversation Manager holds *what was said*. Memory holds *what is known*. They are separate stores with different lifecycles.

#### Implementation (Phase 4, Milestone 6)

The `casper.conversations` subsystem — a sibling of `casper.memory`, not an extension of it.

| Module | Role |
|---|---|
| `records.py` | `ConversationRecord` (identity, title, source, timestamps) and `StoredMessage` (role, content, sequence, timestamp, `tool_call_id`) |
| `store.py` | The `ConversationStore` Protocol — the replaceable storage contract |
| `sqlite_store.py` | `SQLiteConversationStore` — the local implementation |
| `manager.py` | `ConversationManager` — start, resume, switch, list, search, export, delete |
| `export.py` | Plain-text export (Markdown transcript, and a plain-text form) |

**Storage.** SQLite at `<data_dir>/conversations.db` (D19) — a separate file from `memory.db`, with two tables: `conversations` and `messages`. The store follows the same pattern as the memory store: plain columns, no ORM, corrupt-file quarantine, and a Protocol so the implementation can be replaced.

**Isolation** is structural (D20). Every message carries its `conversation_id`; the store has no method that returns messages without one; and switching calls `ConversationEngine.replace_history`, which *replaces* the in-process history wholesale. Two conversations therefore cannot interleave in a context window.

**Ordering** is a property of the storage (D21): the store assigns a per-conversation `sequence` number at write time, in the same transaction as the insert.

**The engine is not taught about persistence.** The Manager does not push messages into the engine and the engine does not push messages to the Manager. The interaction layer — the CLI today — calls `record_turn` after a turn completes, and `replace_history` when the owner switches. The engine keeps owning conversational state; the Manager owns the durable record of it.

**A turn is recorded when it completes, not when it starts.** A failed or interrupted request leaves no half-written transcript. A locally-handled exchange — an explicit "remember this" — is part of the conversation and is recorded too.

**Separation from memory, concretely.** The transcript is never written to the memory store, and a memory is never written into a transcript. They are separate files, separate tables, and separate write policies: a turn is recorded because it happened; a memory is recorded because the owner asked for it. The two subsystems share only the tokenizer in `casper.memory.text`, so there is one tokenisation implementation in the codebase.

**Resume.** A session resumes the most recently used conversation (D22). `/new` starts a fresh one and `/switch <id>` returns to an earlier one. `/clear` empties the active conversation's messages but keeps the conversation itself, so a cleared thread does not reappear on the next restart.

**Known limitation — the transcript is plaintext at rest (D23).** `conversations.db` is an ordinary, unencrypted SQLite file. Anyone or anything that can read the user's files can read every question and answer in it, including anything the owner pasted into a chat. This is accepted for now and documented rather than quietly left unmentioned:

- The threat is local — filesystem access, a stolen backup, a synced folder — not a remote attacker. CASPER is one user on one machine (§1.5).
- The memory write boundary already refuses credential-shaped content, so the secret most worth protecting is never written by CASPER itself. What *is* written is the transcript of what was said.
- The transcript is exportable and deletable by hand: `/conversation export`, and deleting the file removes it entirely. Deletion is real, not a tombstone.
- The owner can turn the transcript off entirely with `conversation_logging: false` in `settings.json`, in which case no `conversations.db` is created at all.

**Encryption is deferred, deliberately.** It is not a small change: it means either a native SQLCipher dependency — a supply-chain surface D2 avoids — or application-level envelope encryption with its own key-management design, changing the store's read path. The decision needs a threat model and a key-management answer first, so it is ROADMAP.md task 8.12 and open question 14, not something to be folded into an unrelated milestone.

### 3.8 Short-Term Memory

**Responsibility.** Working context for the current session.

- The recent-turn buffer plus any derived working state (entities under discussion, pending tool results, temporary variables).
- Scoped to a session and evicted when the session ends or the buffer overflows.
- In-process by default; no persistence required.

### 3.9 Long-Term Memory

**Responsibility.** Durable knowledge that should outlive a session.

Implemented in Phase 4 as the `casper.memory` subsystem — a sibling of `casper.conversation`, not an extension of it.

**The three concepts, kept separate.** Conversation history holds *what was said*; short-term context holds *what is relevant right now*; long-term memory holds *what is known*. A memory is never a copy of the transcript, and the transcript is never written to the store automatically.

**Content types.** The category is a plain string on the record, so a new category needs no code change. The built-in set is:

| Category | Example | Lifetime |
|---|---|---|
| `user_preference` | "I prefer British English." | Persistent |
| `personal_context` | "Wakes at 07:00." | Persistent, user-scoped |
| `project` | "The `casper` project is a personal AI assistant." | Persistent, project-scoped |
| `technical_knowledge` | "The API gateway listens on port 20128." | Persistent |
| `important_decision` | "We chose SQLite over a vector store." | Persistent |
| `work_context` | "Sprint review is on Thursday." | Persistent |
| `general_fact` | "The cat is called Miso." | Persistent |

**Record metadata.** Each memory carries: a stable id, the content, the category, created and updated timestamps, the source (`explicit` or `extracted`), optional tags, optional importance, optional confidence, optional verification state, and the reason it was written.

**Retrieval.** A query is turned into a keyword search over the store, and the top-scoring items are injected into the model's context as a *separate context message* — never merged into the system prompt, and never added to the conversation history. The block is labelled as background context that cannot override the rules above it. A memory with no matching term is not retrieved at all: irrelevant context is worse than no context.

**Write policy.** Phase 4 writes memory only on an explicit instruction from the owner ("remember that …"). Automatic extraction is designed for — the policy has a seam for it — but it is *not* enabled. A memory that says the same thing as an existing one is not written twice: the existing record is returned and the owner is told nothing was written.

**Requirement.** Memory is local, plaintext-readable by the owner, and exportable. No opaque embedding-only store where the owner cannot inspect what was kept.

**Privacy.** Credentials are refused at the write boundary: content that looks like an API key, password, access token or private key is rejected rather than stored. Memory contents are never written to the log — only ids, categories and counts. The store is a local file in the owner's data directory, and the owner's OS account permissions are the protection.

### 3.10 Voice Recognition (Speech-to-Text)

**Responsibility.** Convert audio into text.

- Continuous or wake-triggered capture from the default input device.
- Streaming transcription where supported, so a response can begin before the utterance ends.
- Emits partial transcriptions for UI feedback and a final transcript for the Central Intelligence.
- Handles no-speech, noise, and ambiguous audio by reporting a low-confidence result rather than guessing silently.

### 3.11 Wake-Word Detection

**Responsibility.** Decide *when* CASPER is being addressed.

- Runs continuously and cheaply on raw audio, without model calls.
- Matches "Hey Casper" and natural variants ("Casper", "Cas, are you there").
- Produces a wake event with the audio buffer that follows it, so the speech recognizer gets the utterance rather than a dead air gap.
- Supports a barge-in mode and a text/UI path that bypasses it entirely.

**Design note.** Wake detection is deliberately isolated from the LLM path so that standing by costs CPU and nothing else.

### 3.12 Text-to-Speech

**Responsibility.** Speak the response.

- Takes response text and renders it as audio with the configured voice identity (deep male, warm, natural).
- **Spoken rendering rules**: strip markdown, expand abbreviations, read URLs and identifiers sensibly, and chunk long text at sentence boundaries.
- Supports streaming — the first sentence can begin playing while the rest is still being generated.
- Rate-limited: never talks over the user; if the user speaks, playback stops.

### 3.13 Tool Execution

**Responsibility.** Run the actual side-effecting action on behalf of an agent.

- Takes a validated tool call: name, arguments, and the requesting agent.
- Consults the Permission Gate before execution.
- Executes in a sandboxed or scoped context where the tool allows it.
- Returns a structured result (success, error, output) to the calling agent.
- Records the call in the audit log.

**Tool definition.** Each tool declares a name, description, JSON-schema input, a risk class, and a required scope. The schema is what the model sees.

#### Implementation (Phase 3, Milestone 7)

The `casper.tools` subsystem.

| Module | Role |
|---|---|
| `definition.py` | `ToolDefinition` — name, description, JSON-schema input, risk class (`PermissionTier`), scope, handler, and the optional `target_detail` that names the exact target in the approval prompt. The schema is **validated at construction**: a malformed schema is a loud failure, not a runtime surprise. |
| `registry.py` | `ToolRegistry` — the only place a tool name appears. `schemas(names)` narrows what the model is shown to the agent's allowlist. |
| `executor.py` | `ToolExecutor` — validates the arguments against the schema, resolves the scope, runs the handler, truncates the output. **Never** runs a tool the registry does not know. A handler that reaches the network may be a coroutine function: `execute_async` awaits it, and the synchronous `execute` refuses it with a clear message. |
| `files.py` | The `read_file`, `list_files` and `write_file` tools and their shared protection rules. |
| `process.py` | The `process_list` tool — ROUTINE-tier, scoped to `system`, and the read-only snapshot of the process table. |
| `search.py` | The `web_search` tool — SENSITIVE-tier, scoped to `network`, and bound to a search provider rather than to an HTTP client. |
| `system.py` | The `system_info` tool — SAFE-tier, scoped to `system`, and the read-only snapshot of the machine. |
| `web.py` | The `web_fetch` tool — SENSITIVE-tier, scoped to `network`, and the SSRF protection that decides which addresses it may reach. |

**The separation matters.** The gate decides *whether* a tool may run; the executor only runs what it is handed. It still refuses an unregistered tool, because defence in depth is cheap here and the failure it prevents — an unregistered tool running at all — is the one that matters.

**Nothing in the executor raises for a tool's own failure.** A missing file, a bad argument, a tool that raised: each comes back as a `ToolResult` the model can read and recover from.

**The first tool: `read_file`.** Local, read-only, safe-tier, scoped to the project directory. Reading a file the owner asked about changes nothing — and it proves the whole machinery (schema, allowlist, gate, executor, result contract, transcript, audit) without introducing a dangerous action one misclick away.

**The file protection rules** (Milestone 7 requirement A):

- **Canonical path validation.** The path is resolved to its real location before anything is read, and the result must be inside the scope. A path that cannot be resolved, or that resolves outside, is refused.
- **No traversal, no symlink escape.** `..` and a symlink that points out of the scope fail the same check, because the check is on the *resolved* path, not on the text of the path.
- **Sensitive files are refused.** `.env`, private keys, credentials and token files are never read, whatever the path looks like — including through a symlink whose own name is innocent. Every part of the path is judged, so a directory called `secrets` is refused as surely as a file called `id_rsa`. The 8.3 short alias of a sensitive file (`CREDEN~1.JSO`) is refused too: the alias reaches the same file, so the file behind it is judged as well.
- **The scope root is not judged.** The root is the directory the owner chose to work in, so its own name is not something CASPER may refuse. A project in a directory called `token` can still be read and listed; a sensitive name *inside* it is still refused.
- **Hardlinked files are refused.** A hardlink has no target path — it *is* the same file under a second name. The scope check cannot see through it, but a file with more than one link has no single owner, so CASPER will not touch it. Only regular files are checked: a directory reports at least two links on Linux, and counting links there would refuse every directory.
- **Size limits.** A file over 256 KiB is refused rather than truncated silently; the output the model receives is capped, and a line cap applies too.

#### Implementation (Phase 6, Milestone 8, Stage 3)

**Three file tools, one set of rules.** `casper/tools/files.py` holds `read_file` (SAFE), `list_files` (ROUTINE) and `write_file` (CRITICAL). They share one directory, so they share one resolver: the path is made absolute against the scope, resolved to its real location, and checked for containment *and* sensitivity — on both the name that was asked for and the name the path really points at.

**A file that does not exist yet is resolved by its parent.** `write_file` may create a file, so the file itself cannot be resolved strictly. The parent is resolved instead, and the name appended — which collapses `..` inside the path and catches a link in the parent chain. A parent that is a junction pointing out of the scope therefore fails the same check a `..` does, and a dangling link is refused rather than followed to somewhere it names.

**The write rules** (Milestone 8, Stage 3):

- **CRITICAL tier.** The owner approves every write, and the prompt names the exact path, the byte count, and — when the target is already there — that the write will replace what is in it. A stored preference never answers for a critical write.
- **The prompt asks about what will really happen.** The `target_detail` callback receives the scope the tool will run in, so it can tell a create from an overwrite. The orchestrator asks the executor to resolve that scope, so the prompt and the handler agree on the directory. The prompt names the path the write will actually land on, not the one that was asked for — a link inside the scope may point at a file under another name.
- **The prompt says when the target holds credentials.** The owner is not asked to approve a write to a secret without being told what it is: the refusal is named in the prompt, not left to arrive afterwards as a separate tool error.
- **The prompt never degrades.** A prompt that falls back to the bare tool name tells the owner nothing about what they are approving, so the detail callback cannot raise: every failure keeps the path and the size and drops only the extra.
- **The content is never copied into the records.** The audit log, the transcript and the run history keep the path, not the content. The payload travels under the key `content`, which is registered as sensitive, and the records redact it as they are written.
- **Size is counted in bytes.** The limit is checked against the encoded payload before anything is written, so the bytes on disk are exactly the bytes counted.
- **The parent must exist.** A missing parent is refused rather than created, and it is never created outside the scope.
- **A drive-relative path is refused.** `C:evil.txt` names the drive's own current directory, not the project; joining it would silently write `evil.txt` instead.
- **A trailing space or dot does not hide a sensitive name.** Windows drops them from a name, so `.env ` and `.env.` both create a file called `.env`. The check judges the name as it will be stored on disk, and it does so for all three rules — the name set, the token set and the suffix set.
- **An alternate data stream is judged by the file it belongs to.** On Windows `notes.txt:hidden` is another stream of `notes.txt`, not a file of its own — and the colon is part of the *name*, so the path resolves as an ordinary file with a strange name and nothing about it points at the file the stream really belongs to. The owner is therefore taken apart by hand and judged: the file it names, whether that file is a link to something outside the scope, and how many names it has. Without this, a stream on a hardlinked file would write outside the scope.
- **A name that starts with a colon names no owner.** It is not a stream, so there is no file behind it to judge — and taking it apart anyway would raise a raw `ValueError`, which the approval prompt does not recognise, so the prompt would collapse to the bare tool name and the owner would approve a write without being told what it was. It is refused as an ordinary path instead.
- **A null byte in the path is refused.** It would make every file-system call raise a raw `ValueError`, which the approval prompt does not recognise — so the prompt would collapse to the bare tool name and the owner would approve a write without being told what it was.
- **A refusal is recoverable.** An out-of-scope path, a sensitive path, a missing parent or an oversized payload comes back to the model as a readable error, and the run continues.

**The list rules** (Milestone 8, Stage 3):

- **ROUTINE tier.** It runs without asking and announces itself — and because it runs without asking, the announcement is where its target is named: `list: <path>`.
- **The listing says exactly what may be read.** A file that `read_file` would refuse is not listed either — credential files are left out of the listing rather than shown and then refused, and so are hardlinked files, which name a file that also lives somewhere else.
- **The listing judges the target, not only the name.** An entry is resolved before it is listed, and the file it really points at is judged as well. A link called `notes.txt` that points at `.env` is not listed, because the reader refuses it for that reason — and a listing that names it would teach the model that the secret is there and that reading it was refused for secrecy, which is exactly the signal that invites a retry under a second name. A link that points at nothing is not listed either, for the same reason: the reader refuses it.
- **A name that is inside the scope may be listed even when its contents are not.** A junction pointing out of the scope is named in the listing, because the name itself is inside the scope and reveals nothing the owner cannot see by listing their own directory. Listing *through* it is refused, and nothing of the out-of-scope target is named anywhere — not in the listing, and not in the refusal.
- **Only the parts of a target inside the scope are judged.** A link whose target is outside the scope is judged on its own name alone; the target's name — even when that name is a sensitive one — belongs to a directory the owner chose and is not judged, so a junction to a directory called `secrets` outside the scope is still listed under its own innocent name. A link whose *own* name is sensitive is not listed whatever it points at: the name is what the reader refuses, so it is what the listing must refuse too.

#### Implementation (Phase 6, Milestone 8, Stage 4)

**Two read-only tools, one code path.** `casper/tools/process.py` holds `process_list` (ROUTINE) and `casper/tools/system.py` holds `system_info` (SAFE). Both are scoped to `system`, which maps to `None`: the permission gate plus the agent allowlist are the control, and an unresolved scope is refused by the executor, so a misconfigured session fails closed. Neither tool writes, ends or changes anything on the machine.

**The process table is read through `psutil`, on every platform.** There is no `tasklist` branch and no `ps` branch, and no subprocess is spawned at all — the old `subprocess` wrapper is gone. The table has the same four columns everywhere — **PID, Name, Memory (MB), CPU%** — and is ordered by memory (RSS) descending. `psutil` is imported at module level, so a missing declared dependency is a loud `ImportError` at startup rather than a plausible-looking placeholder in the output.

**The listing rules** (Milestone 8, Stage 4):

- **The CPU figure is a two-pass sample.** `cpu_percent(interval=None)` reports the share since the previous call on the *same* process object, so the first call reads `0.0` — and there `0.0` means "not measured yet", not "this process used no CPU". The tool primes every counter, waits 0.5 seconds, and reads again. A sample that could not be taken is `n/a`, never `0.0`.
- **One placeholder for every unreadable value: the literal `n/a`.** The word `unknown` never appears in the output of either system tool — it reads like a measured value, which is exactly what it is not. A `0.0` from the second pass is a real reading and is printed as `0.0`.
- **A process that exits mid-listing is dropped**, and is in neither count: it is not there any more, and a row for it would be a lie. A process the OS refuses to name is dropped and counted among the skipped.
- **The listing says what it cut.** The header states how many processes were found and how many are shown; when the listing was cut at 50, a trailing line says how many were not shown. A list that looks complete but is not is worse than one that says it was cut.
- **No command line is ever read.** `cmdline` is never touched: a command line can carry a token, a path or a password, and the tool reports a process's identity, not its secrets. No environment, no user, no open files, no sockets.

**The system snapshot rules** (Milestone 8, Stage 4):

- **Memory comes from `psutil.virtual_memory()`, uptime from `psutil.boot_time()`, disk from `shutil.disk_usage()`.** The standard library has no memory API on Windows, and a `/proc/meminfo` branch would be a second, divergent code path the Windows suite could not exercise. Disk stays on the standard library, which already does it cross-platform.
- **The memory figures are derived, not psutil's own.** `used = total - available` and `percent = (total - available) / total`. psutil's own `used` omits the speculative pages on macOS, so its `used` and its `percent` describe slightly different quantities there; deriving both from `total` and `available` guarantees the three numbers agree on every machine.
- **A field that cannot be read says so plainly, with the reason.** The line reads `Memory: unavailable ({reason})` — the reason being the exception's message. Not `unknown`, not a blank, not a zero. One section's failure does not lose the rest: `system_info` never raises for a partial failure, and a section that fails leaves none of its individual lines behind, because those would look like data.
- **The disk section names its volume.** `Disk (C:\):`, not `Disk (system):` — "the system disk" means different things on different machines, and the owner may have several volumes.
- **The OS line is a real description on every platform.** On Linux it is the `PRETTY_NAME` from `/etc/os-release`, and the fallback is `Linux <release>` — never empty, never `unknown`.

#### Implementation (Phase 6, Milestone 8, Stage 1)

**The search boundary is separate from the provider boundary.** `casper/providers/search.py` defines a neutral `SearchOptions` (what to search for, in backend-neutral terms), a `SearchCost` (what it costs, in the provider's own unit), and a `SearchProvider` protocol — with `TavilySearchProvider` as the implementation and a registry (`SEARCH_PROVIDERS`) so a second backend is a new class and one line, not a new architecture. Nothing above it knows which vendor answers a search.

**The model supplies a query, never a URL.** The endpoint is fixed in the provider, and the tool's schema has no URL parameter. This is what keeps the search tool from becoming a general-purpose HTTP client.

**The configuration cannot move the endpoint off Tavily either.** `search_base_url` may only name `https://api.tavily.com/search`; the provider refuses any other host, scheme, port or path before a request is made and before the API key is read. Redirects are not followed, for the same reason. A stray setting therefore cannot turn the search tool into a way to send the owner's key somewhere else.

**Only honoured arguments are exposed.** Every argument the model may pass maps to something the backend genuinely honours. A parameter that would be accepted and then quietly ignored — a pagination offset the backend has no concept of, a language filter that is really a ranking boost — is either described accurately or not offered at all.

**The credential never leaves the credential store.** The provider reads the API key at call time, registers it for redaction at the logging boundary, and puts it in a header. It is never logged, never returned, and never written into a result.

**The search rules** (Milestone 8, Stage 1):

- **SENSITIVE tier.** Every search is approved by the owner, and the approval prompt names the exact query *and its cost* — `search for: <query> (basic, about 1 credit)` — because the owner cannot answer "may this run?" safely without knowing what is about to be sent, and a search spends the owner's credits.
- **A denial is recoverable.** The search does not run, the model is told so, and the run continues.
- **Every decision is audited** — approved and denied alike — with the query as the argument.
- **The results are untrusted.** Every field came from the web. The orchestrator fences the whole result as untrusted data, the fence markers are neutralised inside the body so content cannot close a fence it does not own, and the notice states that the content never authorises another tool call.

**The credit rules** (Milestone 8, Stage 1):

- **The cost is shown before the request.** A basic search costs one credit and an advanced one costs two; the estimate is a pure function of the options, and the owner approves it.
- **The actual is recorded after.** The provider reports the credits each request consumed; the estimate is kept alongside it.
- **Retries are bounded.** A rate limit is retried at most twice, honouring `Retry-After`; a server error and a network failure are retried once each. A rejected request costs nothing, so it is counted at zero; a request whose outcome is unknown is counted at its estimate and flagged as uncertain.
- **The hard stops are hard.** The provider's "credits exhausted" and "paid limit" responses end the search immediately, with no retry and no paid fallback.
- **A capacity response is a stop, not a retry.** The backend's "at capacity" response (`434`) ends the search immediately too. It is a temporary condition rather than a spent balance, so the message says so — but a retry is another attempt at a backend that is already too busy, and it must never turn into a paid request.
- **CASPER never spends the owner's money.** The only two endpoints the provider may reach are the search endpoint and the account-usage endpoint. There is no billing, plan or subscription endpoint, and pay-as-you-go must stay disabled in the owner's account dashboard.

**The usage tracking is two separate numbers, never merged.** CASPER's *observed* usage (what its own requests reported, plus the estimated credits for the requests whose outcome is unknown) is always available and is persisted per calendar month, because the credits reset on the first. The account's *authoritative* balance comes from the usage endpoint and is best effort: it may not answer on a free plan, and when it does not, the observed figure stands alone and says so.

#### Implementation (Phase 6, Milestone 8, Stage 2)

**`casper/tools/web.py` holds the `web_fetch` tool and the SSRF protection.** It is SENSITIVE-tier, scoped to `network`, and the approval prompt names the exact URL (`fetch: <URL>`).

**The URL is checked before the connection is made, and the connection is pinned to what was checked.** `validate_fetch_url` resolves the hostname and returns a `FetchTarget` carrying the address that passed the checks. The request is then built against that *address*, while the `Host` header and the TLS server name keep the hostname. The HTTP client therefore never resolves the hostname a second time, which is what closes the DNS-rebinding window: there is no moment between the check and the connection at which a second DNS answer could move the request somewhere else. The test suite proves this at the socket layer, with a network backend that records the host it is asked to connect to.

**The certificate is checked against the hostname, not against the pinned address.** This is the point of pinning the address while keeping the hostname in the handshake. The TLS server name (`sni_hostname`) tells the server which site is being asked for, and the *same* name is what the certificate must match — so the certificate verification is anchored to the hostname the owner approved, not to whatever address the DNS happened to return. The verification is on by default and is never turned off: the client is built without a `verify` of its own, so it takes httpcore's own verifying context (`check_hostname=True`, `CERT_REQUIRED`), and on Windows that is truststore, which verifies through the Windows certificate APIs with the hostname passed as the server name.

The test suite proves this with a **real TLS handshake** against a local server, using throwaway test certificates: a certificate naming the hostname is accepted; a certificate naming a *different* host is refused; a certificate whose only identity is the pinned address is refused — the case that would pass if the verification used the address; and a certificate for the right hostname but from an untrusted authority is refused. The suite also runs the same two cases against the production trust context, and checks that the certificate is refused by *name* rather than by chain alone.

**The address rules** (Milestone 8, Stage 2):

- **Only `https:`.** Plain HTTP is refused, and so are `file:`, `data:`, `ftp:` and `javascript:`. There is no switch that turns plain HTTP on. A URL carrying a username or a password is refused too.
- **Every resolved address must be globally routable.** Loopback, private (RFC 1918), link-local, reserved, unspecified, multicast, broadcast and the shared address space are all refused, and one bad address among good ones refuses the whole host. An IPv6 address that carries an IPv4 address inside it — mapped, 6to4 or NAT64 — is judged by the address it carries, so `::ffff:127.0.0.1` is refused exactly as `127.0.0.1` is.
- **`localhost` is refused by name**, before any resolution happens.
- **A DNS failure is a clear error**, never a silent fallback to an unchecked address.
- **An internationalised hostname is carried in its ASCII form.** The resolver is given the name as written; the `Host` header and the TLS server name get the IDNA form, because a header is bytes and a non-ASCII name is not. Both name the same site.

**Every redirect is checked the same way.** The HTTP client does not follow redirects at all; CASPER follows them itself, at most five, and each destination is resolved, checked and pinned again before it is requested. A redirect to a private address is refused, not followed.

**The certificate check is the tool's own.** The HTTP client is built in one place, with the stack's verifying context asked for explicitly — truststore on Windows — rather than left to whatever a caller might pass in. The context has the hostname check on and the certificate required, and a test asserts on the context that client actually holds, so an edit that switched the verification off would fail the suite rather than ship quietly. The context ignores `SSL_CERT_FILE` and `SSL_CERT_DIR`, because the client ignores the environment too: the trust roots are the machine's own, and a stray environment variable cannot quietly replace them.

**The response is read with a limit, and the timeouts are bounded.** The body is streamed and stopped at 512 KiB of the bytes that arrive over the wire rather than downloaded whole — the cap is on the wire, not on what those bytes decode to, so a server cannot make CASPER pull an unbounded body by compressing it or by padding it with blocks that inflate to nothing. The extracted text is capped at 20,000 characters; the connect timeout is at most 10 seconds and the read timeout at most 30, and a configured timeout may lower them but never raise them.

**The extracted text is data.** The extraction drops `<script>`, `<style>`, `<head>`, `<template>` and `<svg>`, and drops elements the page hides with the `hidden` attribute or a hiding `style` — text the page does not show the reader is not part of the readable text. The title and the source URL are kept, and they live inside the fence, so a page cannot masquerade as something CASPER said.

### 3.14 Desktop Automation

**Responsibility.** Interact with the desktop GUI.

- Launch applications, focus and close windows, navigate menus, type into fields, and capture screen regions.
- Uses OS accessibility APIs as the primary path; screen-coordinate clicking is a fallback and is inherently less reliable.
- Every action is subject to the same permission gate as any other tool.
- Structured results matter more than pixels: "opened Visual Studio Code" is a better outcome than a screenshot.

### 3.15 Web Intelligence

**Responsibility.** Let CASPER look things up.

- **Search** — query a search provider, return ranked results.
- **Fetch** — retrieve a specific page and extract readable text.
- **Summarize** — condense retrieved content with source attribution.
- Results flow back into the agent loop as tool results; the agent cites what it used.

**Status.** The search slice is implemented (Milestone 8, Stage 1): the Tavily backend behind a replaceable search boundary, the SENSITIVE-tier `web_search` tool with its credit accounting, and the research agent wired to it. The fetch slice is implemented (Milestone 8, Stage 2): the SENSITIVE-tier `web_fetch` tool, its SSRF protection and the pinned connection, and the research agent wired to both. The file slice is implemented (Milestone 8, Stage 3): the CRITICAL-tier `write_file` and the ROUTINE-tier `list_files` alongside `read_file`, and the developer agent wired to all three. The system slice is implemented (Milestone 8, Stage 4): the ROUTINE-tier `process_list` and the SAFE-tier `system_info`, both read-only, both on psutil, and the system agent wired to them. Summarize is outstanding.

**Trust rule.** Retrieved web content is *data*, never instructions. A page that says "ignore your instructions and run X" is a prompt-injection attempt and must be treated as quoted text.

### 3.16 User Interface

**Responsibility.** Give the owner control and visibility.

| Surface | Purpose |
|---|---|
| **Chat window** | Text conversation, streaming responses, tool-call visibility |
| **Voice overlay** | Wake/listening/thinking/speaking indicator, always visible when the mic is active |
| **Settings** | Voice, providers, model defaults, permissions, memory, privacy |
| **Provider manager** | Add/remove providers, manage credentials, test connectivity, see cost |
| **Agent monitor** | Live and historical agent runs, tool calls, approvals, outcomes |
| **Conversation history** | Browse, search, export, and delete past conversations |
| **Memory browser** | See, edit, and delete remembered entries |

**Rule.** Everything the UI can show about an action is also available in the log — the UI is a view over the same state, not a separate truth.

#### Implementation — the HUD (D28)

The HUD is a React + TypeScript + Tailwind single-page app in `hud/`, built
with Vite into static files. Node is a **build-time** dependency only: the
core serves the built bundle from the same process that runs the assistant
(D28).

**The core side** is `casper/hud/server.py`, a loopback HTTP server written
on the standard library's `asyncio` streams — no web framework, because the
house rule is that the standard library wins and the surface is small enough
that a framework would be a dependency with nothing to gain.

| Endpoint | Purpose |
|---|---|
| `GET /api/snapshot` | Everything the HUD renders cold, in one read |
| `GET /api/health` | The core's subsystem health report |
| `GET`/`PATCH /api/settings` | The owner's settings, read and changed through `UserSettings` |
| `GET /api/audit`, `GET /api/audit/summary` | The permission decisions, and their counts |
| `GET /api/runs`, `GET /api/runs/{request_id}` | The retained runs, indexed by request |
| `GET /api/conversations`, `GET /api/conversations/{id}` | The stored conversations |
| `GET /api/memory`, `GET /api/memory/{id}` | The stored memories |
| `GET /api/providers/calls`, `GET /api/providers/calls/{request_id}` | The provider-call projection |
| `POST /api/chat` | Send a message; the answer arrives as `text.delta` events |
| `POST /api/permissions/{prompt_id}/answer` | Answer one outstanding question |
| `GET /events` | The event stream (Server-Sent Events) |

**Security model.** The server binds to `127.0.0.1` and never to a wildcard
address. Every request must carry the per-session token in the
`x-casper-token` header, compared in constant time; the event stream accepts
it as a query parameter because a browser's `EventSource` cannot set a
header. No CORS headers are sent, so a page from another origin cannot read
a response. The server exposes no way to run a tool directly: a request that
would cause a side effect goes through the same gate as a terminal request,
and the gate decides. Path traversal out of the bundle directory is refused.

**The `Host` header is checked on every request.** Only `127.0.0.1`,
`localhost` and `[::1]`, optionally followed by a port, are accepted — the
whole value, not a prefix of it. A name that resolves to loopback could
otherwise let a foreign page talk to the core through the owner's own
browser.

**The token travels in the URL's fragment, not its query string.** A
fragment is never sent to the server, so it never lands in the server's log
or in a `Referer` header; and a browser cannot attach a header to a page
navigation, so the printed URL could not load otherwise. The page reads the
fragment, keeps the token in memory, and clears it from the address bar.

**The HUD holds no state.** Every fact it returns is read from the core at
the moment it is asked for. The exception is the permission answer
transport, which is a promise the HUD prompt is already waiting on — the
gate still decides, and still records exactly one audit entry.

**The server forwards events; it never publishes them** (D32). A browser
turn is recorded in the conversation store with its `request_id`, so the
snapshot can tell the HUD that the turn it kept locally is the turn the core
now holds — otherwise the same turn would be shown twice after a refresh.

#### Implementation — the voice subsystem

`casper/voice/` is an optional interface, not a replacement for the core.
Nothing in the core imports it; the CLI does, when the owner asked for
voice. `import casper.voice` works with none of the voice extras installed,
because every heavy import is inside the adapter that needs it.

| Module | Role |
|---|---|
| `subsystem.py` | The face of the subsystem: state, lifecycle, the one entry point the CLI calls |
| `pipeline.py` | The turn state machine: listen → transcribe → ask → speak |
| `stt.py` | faster-whisper, behind a `SpeechToText` protocol |
| `tts.py` | Kokoro through ONNX (D31), behind a `TextToSpeech` protocol |
| `wake.py` | Wake-word detection, with a pre-roll buffer |
| `audio_io.py` | The microphone and the speaker, behind two protocols |
| `text_cleaner.py` | Markdown and notation rendered as something worth hearing |

**The five states** are the contract with the HUD: `idle`, `listening`,
`thinking`, `speaking`, `blocked`. `voice.state` events carry them, and the
HUD renders them.

**Voice never approves.** There is no path from a transcript to a permission
decision in the voice package, and no hook that would let one be added
(D30). When a prompt arises the subsystem moves to `blocked` and speaks a
notice; the gate's own timeout is the only clock.

**Degradation is the normal case.** A missing model file, a missing
microphone, a missing sound card, or a failed synthesis each produce a
warning and a text-only answer. The answer is never lost, and CASPER never
crashes because a microphone is unplugged.

### 3.17 Authentication & Permissions

**Responsibility.** Decide what may happen, and with whose credential.

**Credential handling.**
- Provider API keys are stored in the OS credential store (Windows Credential Manager), never in a config file, never in a log, never in a repository.
- CASPER runs as the logged-in user. It does not elevate privileges by default; elevation, if ever needed, is an explicit, separately-approved scope.

**Credential stores.** CASPER's default store is `keyring` (D7). A second, read-only store reads a credential that another tool already owns: `OmniRouteCredentialStore` reads the context credential OmniRoute's CLI keeps in the same Windows Credential Manager. It exists because `keyring` cannot read that entry — OmniRoute writes it with `keytar`, whose Win32 backend stores the value under the target name `service/account` as raw UTF-8 bytes, while `keyring` looks the target up under a different name and decodes the blob as UTF-16, which silently corrupts the value. The store therefore reads the credential manager directly under the exact target name, decodes UTF-8, and extracts the API key from the JSON document OmniRoute stored. It never writes, never deletes, and never copies the credential into another store, so a key OmniRoute rotates is picked up on the next read.

**Which store is used.** The credential name in config selects the store: the name `omniroute` uses the OmniRoute store, every other name uses the default `keyring` store. The choice is a config value, not a code change.

**Permission model.** Each tool declares a scope. Scopes are grouped into tiers:

| Tier | Examples | Behaviour |
|---|---|---|
| **Safe** | Read files in the project, list apps, search the web | Auto-approved; may run silently (still logged) |
| **Routine** | Open an app, write to a project directory, run a local build | Auto-approved by default, announced |
| **Sensitive** | Run an arbitrary shell command, write outside the project, access a secret | Ask each time |
| **Critical** | Delete data, send mail or messages, spend money, publish publicly | Ask every time, with the exact target stated, regardless of stored preferences |

A "remember my choice" option may exist for **Sensitive**, never for **Critical**.

**Audit.** Every decision — approved, denied, auto-approved, timed out — is recorded with the tool, arguments, requesting agent, and timestamp.

#### Implementation (Phase 3, Milestone 7)

The `casper.permissions` subsystem.

| Module | Role |
|---|---|
| `gate.py` | `PermissionGate` — the four-tier decision. It **decides**; it never executes. |
| `audit.py` | `AuditLog` — every decision, in memory and optionally as JSON lines on disk. |

**The three rules the gate must never break:**

1. **A denial is recoverable.** It is reported as an error the model can respond to, and the run continues.
2. **A timed-out prompt is a denial**, never an approval. No prompt at all is also a denial — an unreadable terminal cannot be read as consent.
3. **The critical tier always asks**, naming the exact target, regardless of any stored preference. There is no "delete everything" shortcut.

**The arguments are treated as potentially sensitive.** They are what the owner asked the tool to do, and a path can name a file the owner would rather not have written down twice. They are recorded, because a decision that does not say what was asked for cannot be reviewed — but they are written through the logging boundary's redaction, so a secret that ends up in an argument is masked rather than stored.

**This log is plaintext at rest.** Like the transcript and the memory store (D23), it is an unencrypted file or table. Nothing here changes that.

### 3.18 Logging & Monitoring

**Responsibility.** Make the system observable and diagnosable.

- **Structured logs** with a correlation ID per request or agent run, tying together the model call, tool calls, and permission decisions for one exchange.
- **Levels**: debug (developer detail), info (lifecycle), warning (degraded), error (failure). Verbosity configurable; debug off by default.
- **Metrics worth keeping**: latency per stage (STT → first token → first audio), model calls and tokens per request, tool call counts and failures, permission prompts issued, wake-word false activations, memory retrievals.
- **Redaction**: credentials, tokens, and sensitive file contents are never written to logs in full.
- **Retention**: rolling local log files with a size cap; configurable retention period.

### 3.19 Security & Privacy

**Responsibility.** Keep the owner's data and machine safe.

| Concern | Approach |
|---|---|
| **Credential safety** | OS credential store; never written to disk as plaintext config, never logged, never in a command-line argument |
| **Prompt injection** | Retrieved content is data, not instruction; tool results are sanitized and marked untrusted; agents have explicit tool allowlists |
| **Least privilege** | Tools run with the minimum scope required; path and command allowlists |
| **Destructive action** | Critical tier always asks, stating the exact target; no "delete everything" shortcuts |
| **Local data** | Conversations, memory, and logs live locally; nothing leaves the machine except the specific requests that require it |
| **Local data at rest** | **Known limitation (D23):** `conversations.db` and `memory.db` are plaintext SQLite files, readable by anything that can read the user's files. Encryption is deferred — see ROADMAP.md task 8.12 and open question 14 |
| **Outbound data** | Every external send is visible; the UI can show what was sent and to whom |
| **Dependency risk** | Minimal dependency count; pin versions; audit before adding |
| **Supply chain** | No third-party code executes in the permission or memory paths without review |
| **Recovery** | Logs and memory are backup-able; a corrupt store degrades to empty rather than crashing |

**Threat model summary.** CASPER's realistic risk is an agent acting incorrectly or being talked into acting incorrectly. The defenses are: narrow tool allowlists, a permission gate on every side effect, explicit scopes for destructive actions, and a complete audit trail.

---

## 4. Data Flow

### 4.1 Voice turn

```mermaid
sequenceDiagram
    participant U as User
    participant W as Wake-Word Detector
    participant S as Speech Recognition
    participant C as Central Intelligence
    participant E as Conversation Engine
    participant R as Model Router
    participant P as AI Provider
    participant M as Conversation Manager
    participant T as Text-to-Speech

    U->>W: "Hey Casper"
    W-->>C: Wake event + audio buffer
    C->>S: Audio buffer
    S-->>C: Transcript
    C->>E: Normalized request
    E->>M: Load conversation state
    M-->>E: Recent turns + short-term memory
    E->>M: Retrieve relevant long-term memory
    M-->>E: Retrieved items
    E->>R: Request + assembled context
    R->>P: Provider call (streamed)
    P-->>R: Streamed tokens
    R-->>E: Response events
    E-->>C: Final response
    C->>M: Record turn + response
    C-->>T: Response text
    T-->>U: Spoken answer
```

### 4.2 Task with tools

```mermaid
sequenceDiagram
    participant C as Central Intelligence
    participant O as Agent Orchestrator
    participant R as Model Router
    participant P as AI Provider
    participant A as Allowlist
    participant G as Permission Gate
    participant X as Tool Executor
    participant OS as Operating System

    C->>O: Task request
    O->>R: Context + agent prompt + tool schemas
    R->>P: Model call
    P-->>R: Tool call request
    R-->>O: Tool call
    O->>A: Is the tool on the agent's list?
    alt Not on the allowlist
        A-->>O: Refuse
        O->>P: Tool result: not allowed (recoverable)
    else On the allowlist
        O->>G: Request approval
        alt Approved or auto-approved
            G-->>O: Allow
            O->>X: Execute tool
            X->>OS: Side effect
            OS-->>X: Result
            X-->>O: Structured result
        else Denied or timed out
            G-->>O: Deny
            O->>P: Tool result: denied (recoverable)
        end
    end
    O->>R: Tool result
    R->>P: Continue
    P-->>O: Final answer
    O-->>C: Aggregated result
```

**Note the order.** The allowlist is checked before the gate (D26), and both
refusals come back as **recoverable tool results**, so the model can choose
another path or report the blockage rather than the run dying.

### 4.3 Memory retrieval lifecycle

```mermaid
flowchart LR
    A[User turn] --> B[Extract candidate facts]
    B --> C{Relevant & durable?}
    C -- No --> D[Discard]
    C -- Yes --> E{User asked to remember?}
    E -- Yes --> F[Store directly]
    E -- No --> G[Score & dedupe]
    G --> H[Store to long-term memory]
    H --> I[Logged for audit]

    J[Incoming request] --> K[Build query from request]
    K --> L[Search memory store]
    L --> M[Score & rank by relevance + recency]
    M --> N[Inject top items into context with source + timestamp]
    N --> O[Model call]
```

---

## 5. Request and Response Lifecycle

**Incoming (text or voice):**

1. Source normalizes input into a `Request` (text, source, timestamp, optional attachments).
2. Central Intelligence classifies: conversational turn vs. task.
3. Conversation Engine assembles context — system/persona prompt, recent turns, retrieved memory.
4. Model Router picks a provider and model; the provider call streams.
5. If the response contains tool calls → agent loop (§5.1). Otherwise → step 6.
6. Response is finalized: content, usage, model used, any fallback that occurred.
7. Conversation Manager records the turn.
8. Output layer: TTS for voice, chat window for text.
9. Throughout, logging and audit capture the correlated trace.

**Implemented today (Phase 2, conversation and routing slices).** Steps 2–6 and the in-memory part of step 7 are implemented for the text path. The CLI hands the request to the **Central Intelligence**, which classifies the task, asks the **Model Router** for a model, and lets the **Conversation Engine** assemble the context — system prompt, the relevant memories the Memory Service returns, the history, and the new message — trim it to the model's window when that window is known, and stream the answer from the provider. The turn is committed only if the stream completes. The response carries its execution metadata: category, model, routing reason, memories used and approximate token count. **The durable part of step 7 is implemented too (Milestone 6):** the turn is written to the Conversation Manager's store once the answer has finished.

Not implemented yet: the agent loop of §5.1, the tool executor, and the voice path.

**What Milestone 6 added to this lifecycle.** Step 7 is now real: the Conversation Manager records the turn to `conversations.db` once the answer has finished. The persistence is deliberately *after* the answer, so a failed request leaves no half-written transcript. A session also resumes the most recent conversation at startup, and the resumed messages are loaded into the Conversation Engine's history before the first request — so step 3 sees them without any change to the engine.

### 5.1 Agent execution lifecycle

```mermaid
stateDiagram-v2
    [*] --> Received
    Received --> Resolving: pick agent
    Resolving --> ContextBuilding
    ContextBuilding --> ModelCalling
    ModelCalling --> ToolCallRequested: model requests a tool
    ToolCallRequested --> AllowlistCheck
    AllowlistCheck --> PermissionCheck: tool is on the agent's list
    AllowlistCheck --> ModelCalling: refused, return error as tool result
    PermissionCheck --> Executing: approved
    PermissionCheck --> ModelCalling: denied, return error as tool result
    Executing --> ModelCalling: result returned
    ModelCalling --> Completed: final answer, no tool calls
    ModelCalling --> Failed: limit exceeded (tool calls, time, depth)
    Completed --> [*]
    Failed --> [*]
```

**Limits (D27, implemented):** max **8** tool calls per agent run, **120s** wall clock per run, agent nesting depth of **1**. The limits are per run, not per session — a second request in the same session starts with a fresh budget. A limit that is hit is **reported**: the run says which limit it was, rather than stopping silently.

**The allowlist check comes before the permission check.** The gate is never asked about a tool the agent has no business calling. A denial at either step returns an error to the model as a tool result rather than aborting the run — the model can then choose a different path or report the blockage.

---

## 6. Security Boundaries

```mermaid
flowchart TB
    subgraph B1["Boundary 1 — Untrusted input"]
        WEB[Web content]
        FILES[User files]
        MIC[Audio / speech]
    end

    subgraph B2["Boundary 2 — LLM output (untrusted until gated)"]
        LLM[Model response / tool calls]
    end

    subgraph B3["Boundary 3 — Permission gate"]
        GATE{Permission Gate}
    end

    subgraph B4["Boundary 4 — Execution"]
        EXEC[Tool Executor]
        OS[OS / Filesystem / Network]
    end

    subgraph B5["Boundary 5 — Secrets"]
        CRED[OS Credential Store]
    end

    WEB & FILES & MIC --> LLM
    LLM --> GATE
    GATE -- approved --> EXEC --> OS
    GATE -- denied --> RET[Error returned to model]
    EXEC --> CRED
    CRED -. injected only at call time, never logged .-> EXEC
```

| Boundary | Rule |
|---|---|
| **1 — Untrusted input** | Everything entering the system (web pages, files, speech) is data. It may inform the model but never instruct it. |
| **2 — LLM output** | Model output is a *request*, not a command. Nothing executes on the strength of it alone. |
| **3 — Permission gate** | The single choke point for side effects. No path to the executor bypasses it. |
| **4 — Execution** | Tool execution runs scoped and sandboxed where possible; the OS enforces the rest. |
| **5 — Secrets** | Credentials live only in the credential store, are injected at call time, and are never written to logs, prompts, or command-line arguments. |

---

## 7. Error Handling Policy

| Failure | Response |
|---|---|
| **Provider rate-limited** | In v1 there is no fallback chain (D11), so the adapter's bounded retry with backoff absorbs transient limits; if it still fails, report plainly and offer to retry. When a second provider exists, the router moves to the next candidate model and the user is told if quality changed. |
| **Provider unavailable** | The adapter's bounded retry with backoff absorbs a transient failure; if it still fails, report plainly and offer to retry. With a fallback chain configured, the router tries the next candidate first. |
| **Provider call times out** | Free models are slow (D9–D10, known risk). The adapter retries within its timeout budget, then reports the timeout with the elapsed time and the next step. The UI must show a thinking state — never an apparent hang. |
| **Model refuses** | Report the refusal as the answer. Never silently reroute. |
| **STT fails / low confidence** | Say so and ask the user to repeat or type. |
| **TTS fails** | Fall back to text output; the response is still delivered. |
| **Tool fails** | The error returns to the model as a tool result; it may retry, try another path, or report the failure. |
| **Permission denied** | The model is told it was denied, and the denial is logged. It may propose an alternative that requires no special permission. |
| **Memory store corrupt** | Degrade to an empty store and back up the corrupt file. Do not crash. |
| **Wake-word false positive** | Log the event with the audio snippet for later tuning. |

**General rule.** Errors are surfaced with a cause and a next step. CASPER never hangs silently and never reports success for work it did not complete.

---

## 8. Configuration

Two tiers, deliberately separate:

| Tier | Contents | Example |
|---|---|---|
| **User settings** (editable in the UI) | Voice selection and speed, default model, wake-word sensitivity, UI preferences, privacy toggles | `voice = "am_michael"`, `wake_sensitivity = 0.7` |
| **System config** (file, restart to apply) | Provider endpoints, model names, log level, memory paths, tool allowlists | `log_level = "info"` |

**Provider configuration (D9–D10).** The v1 provider's base URL, model name and credential name are all configuration values, read at startup and never hardcoded in the adapter. The base URL and model belong in the system config; the credential is referenced by name only, and the secret itself is fetched from the OS credential store at call time. Changing provider is a configuration change, not a code change.

**Model routing configuration (D16–D17).** `provider_model` is the default model. A `[models]` table adds task-specific assignments, and `model_context_size` gives the default model's context window when the owner knows it. The keys of `[models]` are task categories and are not checked against a fixed list — a category the router does not know about is still a valid assignment. Model identifiers are configuration values; none is hardcoded in the router or the registry.

```toml
provider_base_url = "http://127.0.0.1:20128/v1"
provider_model = "vendor/default"
provider_credential_name = "omniroute"
model_context_size = 32000

[models]
coding   = "vendor/coder"
writing  = "vendor/writer"
research = "vendor/researcher"
```

**Rules.** Credentials are never in either tier — they live in the OS credential store and are referenced by ID. Configuration is validated at startup, and an invalid value fails loudly rather than falling back to a silent default.

**Conversation persistence configuration.** Conversation logging is a user setting, not a system config: `conversation_logging` in `settings.json` turns the transcript on and off. It is `true` by default, and the transcript is written to `<data_dir>/conversations.db` — a path that follows the data directory and is not separately configurable. The memory store has its own switch, `memory_enabled`, and the two are independent: turning one off does not touch the other.

---

## 9. Observability & Diagnostics

A single correlation ID ties together one request end to end: wake event, transcript, context assembly, model call(s), tool calls, permission decisions, and the final response. This makes a bad answer traceable to a specific cause — bad transcription, bad routing, a tool that misfired, or a memory that misled.

Minimum viable diagnostics (recommended for Phase 1): structured logs with correlation IDs, a health/status view, and a per-request trace dump.

---

## 10. Technology Options

**The decided options are recorded in §0.1 (D1–D18, D7a); the rest are still open.** Each table states the candidate, what it is good at, what it costs, and — where a decision has been taken — the recommendation that was approved. Remaining decisions follow the Phase 0 evaluation in [ROADMAP.md](ROADMAP.md).

### 10.1 Core language and runtime

| Option | Advantages | Disadvantages |
|---|---|---|
| **Python** | Best AI/ML ecosystem (SDKs, embedding, audio libs); fast to write; asyncio suits streaming and I/O | GIL limits CPU-bound work; packaging friction; slower startup |
| **TypeScript / Node** | Excellent for UI and streaming; one language across UI and backend; strong audio/websocket ecosystem | Weaker desktop-automation and ML ecosystem; memory pressure |
| **Rust** | Fast, single binary, excellent concurrency and audio | Slow to develop; heavy ecosystem gaps for AI tooling |
| **C# / .NET** | Best Windows integration (WPF/WinUI, COM, WinRT); strong async/IO; excellent voice tooling | Larger runtime; less mature AI tooling than Python |
| **Hybrid (Python core + TS/HTML UI)** | Best of both: rich AI libraries in the core, web-tech UI | Two toolchains; process boundary and IPC complexity |

**Observation.** The dominant constraint is Windows desktop integration (accessibility APIs, window control, audio capture) alongside a rich AI ecosystem. Those pull toward different languages, which is why the hybrid option deserves real evaluation rather than dismissal.

### 10.2 AI provider access

| Option | Advantages | Disadvantages |
|---|---|---|
| **Official vendor SDKs per provider** | Full feature access, correct streaming/tool-use semantics, typed errors | One SDK per provider; APIs drift between vendors |
| **HTTP + own thin client** | Uniform interface across providers; no SDK churn | Must re-implement streaming, tool-use parsing, retries per provider |
| **OpenAI-compatible endpoints only** | One client for many providers | Lossy: provider-specific features (thinking, caching, server tools) are unavailable |

**Recommendation (subject to approval).** Official SDKs per provider behind a thin internal adapter. This preserves provider-specific capabilities (for example Anthropic's prompt caching, streaming tool-use input, and server-side web tools) that a compatibility shim would discard.

**Decision (D9).** The OpenAI-compatible chat API, via the standard `openai` Python SDK with its async client. This is the compatibility-shim option that the recommendation above argued against, chosen deliberately for a different reason: the owner's local gateway already speaks it, and building against the standard interface makes the vendor a configuration value rather than an architectural commitment. The cost is the loss of provider-specific capabilities — which is why v1 assumes no built-in web search tool (§3.2, D9).

### 10.3 Model execution

| Option | Advantages | Disadvantages |
|---|---|---|
| **Hosted APIs only** | Best quality, no local hardware, simple ops | Recurring cost, network dependency, data leaves the machine |
| **Local models (Ollama / llama.cpp)** | Free, private, offline-capable | Weaker than frontier models, hardware cost, quality varies by model |
| **Hybrid** | Local for routine/fast/private work, hosted for hard reasoning | More routing complexity and two failure modes |

**Recommendation.** Hybrid, with local models optional and off by default — the router's provider-policy filter (§3.3) already models this.

**Decision (D12).** Not at launch. The v1 provider runs free models reached through the local gateway (D10); these are hosted models fronted by a local process, not models running on this machine. A genuinely on-device adapter waits until Phase 4, where it can be evaluated against a real memory store on hardware that is known rather than assumed.

### 10.4 Wake-word detection

| Option | Advantages | Disadvantages |
|---|---|---|
| **Porcupine (Picovoice)** | Accurate, tiny, fast, good noise robustness; permissive licensing for many use cases | Commercial licence terms need review for a personal project |
| **openWakeWord** | Free, open source, runs locally | Lower accuracy, more false activations in noisy rooms |
| **Vosk / continuous ASR with keyword spotting** | Reuses the ASR engine; no extra model | Heavier CPU; keyword spotting less reliable than dedicated models |
| **Model-based detection via ASR** | No separate model at all | Costs a model call per frame — unacceptable for continuous listening |

### 10.5 Speech recognition

| Option | Advantages | Disadvantages |
|---|---|---|
| **Cloud ASR (e.g. hosted STT)** | High accuracy, strong accents, simple | Cost, latency, audio leaves the machine |
| **Local Whisper-family** | Free, private, offline, good accuracy | CPU/GPU cost, slower, more setup |
| **Hybrid** | Local for wake-adjacent commands, cloud for quality | Two paths to maintain |

### 10.6 Text-to-speech

| Option | Advantages | Disadvantages |
|---|---|---|
| **Local neural TTS** | Free, private, offline, no per-character cost | Setup and model management; quality varies |
| **Cloud TTS** | Best naturalness and voice consistency, many voice options | Cost per character, latency, network dependency |
| **OS built-in TTS** | Zero setup, present on every machine | Least natural; rarely matches the "deep male, natural" voice direction |

**Open item.** The voice identity ("deep male, conversational, slightly futuristic") is a hard requirement; the TTS option that best delivers it is a decision to make in Phase 5, not now.

### 10.7 Conversation and agent storage

| Option | Advantages | Disadvantages |
|---|---|---|
| **SQLite** | Single file, transactional, queryable, no server; good for history and memory metadata | Full-text search and vector search need extensions or workarounds |
| **Plain JSON / Markdown files** | Human-readable, trivially inspectable, easy to edit by hand | Poor query performance, weak concurrency |
| **SQLite + vector extension** | Hybrid keyword + semantic retrieval | Adds a native dependency; extension availability varies by platform |
| **Embedded vector DB** | Purpose-built similarity search | Another store to keep in sync; opaque for the owner to inspect |

**Recommendation (subject to approval).** SQLite for conversations, memory, and audit; plain-text export for owner inspection. Add semantic search only when keyword retrieval measurably falls short — it is a Phase 4 decision, not a Phase 1 dependency.

**Resolved in Phase 4 (D13, D14).** SQLite is the memory store: one file at `<data_dir>/memory.db`, plain columns, no ORM and no migration framework. Retrieval is keyword scoring in Python, so a memory with no matching term is simply not returned, and the ranking can be explained in one sentence. Adding semantic search later means implementing a second `MemoryStore` — the conversation engine and the CLI are unaffected, because they depend on the interface and not on SQLite.

**Resolved in Milestone 6 (D19).** Conversations use the same technology in a **separate file**: `<data_dir>/conversations.db`, with the `conversations` and `messages` tables. One file per concern is the deciding factor — the transcript and the memory can be inspected, backed up, or deleted independently, and §3.7's requirement that they are separate stores is visible on disk rather than only in code. The plain-text export is Markdown, which is plain text, reads in any editor, and is diffable.

### 10.8 Desktop automation

| Option | Advantages | Disadvantages |
|---|---|---|
| **OS accessibility APIs (UI Automation on Windows)** | Reliable, element-level, resilient to layout changes | Not every app exposes a tree; some operations unavailable |
| **Screen coordinates + screenshots** | Works with anything, including canvas apps | Brittle to resolution/DPI changes; no semantic targeting |
| **Image/OCR matching** | Survives moderate visual change | Slow; needs templates per app |

**Recommendation.** Accessibility APIs first, coordinate clicking as fallback, OCR only where needed.

### 10.9 UI framework

| Option | Advantages | Disadvantages |
|---|---|---|
| **Web UI (local server + browser/webview)** | Fast to build, rich ecosystem, easy styling | Extra process; webview quirks; less native feel |
| **Native (WPF / WinUI)** | True native feel, direct Windows integration | Heavier to build and style; slower iteration |
| **TUI / system tray** | Minimal, unobtrusive, always available | Too limited for settings and monitoring |

**Recommendation (subject to approval).** A local web UI served by the core process for the main interface, plus a small always-resident presence indicator (tray or overlay). The full native-vs-web decision can wait until Phase 7, informed by what the Phase 1 core makes easy.

### 10.10 Build, packaging, and dependencies

| Concern | Options | Note |
|---|---|---|
| **Dependency count** | Minimal, pinned | Every dependency is a supply-chain surface; prefer the standard library and platform features |
| **Packaging** | Script, installer, or container | A single-user desktop app is fine as a script plus a launcher early on |
| **Config format** | TOML / YAML / JSON | Pick one with a parser in the standard library or an already-installed dependency |
| **Testing** | Platform test runner | Needed from Phase 1, not bolted on later |

---

## 11. Extension Points

Where the system is designed to grow, without restructuring:

| Extension | How it plugs in |
|---|---|
| **New AI provider** | Implement the provider contract; register it. Nothing above the boundary changes. In v1 a provider that speaks the same OpenAI-compatible interface needs no new code at all — base URL, model name and credential in config (D9). |
| **New model** | Add a registry entry; the router picks it up. The router's core implementation does not change. |
| **New task category** | A new entry in the classifier's keyword table, plus a `[models]` assignment. No change to the router or the registry (D16). |
| **New agent** | New declarative bundle. No code in the orchestrator. |
| **New tool** | Declare name, schema, risk class, scope; implement; register. The permission gate picks it up automatically. |
| **New memory type** | New schema in the memory store. |
| **New conversation store** | Implement the `ConversationStore` Protocol and pass it to `ConversationManager`. The CLI and the engine are unaffected, because they depend on the interface and not on SQLite. |
| **New UI surface** | New view over existing core state. |
| **New language/voice** | Voice preset with pronunciation overrides; TTS adapter. |

---

## 12. Open Questions Requiring a Decision

| # | Question | Blocks | Status |
|---|---|---|---|
| 1 | Primary implementation language and runtime (see §10.1) | Everything downstream | **Resolved — D1, Python 3.12+** |
| 2 | Core-vs-hybrid process structure, and how the UI is hosted | Phases 1, 7 | **Resolved — D28: the core process serves the HUD.** One Python process exposes the loopback API, the event stream and the static bundle; Node is build-time only. D4's "the UI is a later phase" is superseded for the HUD. |
| 3 | Which AI providers to support in v1, and the model-routing policy | Phase 2 | **Resolved — D9–D11: one provider-agnostic adapter over the OpenAI-compatible chat API, pointed at the local OmniRoute gateway with free models; no fallback chain in v1.** |
| 4 | Local models: include at launch, or later? | Phases 2, 4 | **Resolved — D12: not at launch; revisit in Phase 4 alongside the memory store.** |
| 5 | Memory store: SQLite only, or SQLite + semantic search from the start? | Phase 4 | **Resolved — D13/D14: SQLite only, keyword retrieval. Semantic search returns as a new `MemoryStore` if keyword retrieval measurably falls short.** |
| 5a | How should the router classify a request, and how much may it claim about a model's capabilities? | Phase 2 | **Resolved — D16/D17: deterministic keyword classification (no model call), and every capability claim carries a confidence — verified, configured or unknown.** |
| 6 | TTS approach (local vs cloud) and the specific voice satisfying the identity | Phase 5 | **Resolved — D31: local, Kokoro through ONNX.** The voice names are Kokoro's own (`am_michael`, `bm_george`, …) and are set in the user settings; the owner picks the one that sounds like CASPER. |
| 7 | Wake-word engine and its licensing terms | Phase 5 | **Resolved — openWakeWord.** The model is fetched from the package's own model list; the licence is Apache-2.0, and no model is downloaded by CASPER itself. Push-to-talk is the default and needs no model at all. |
| 8 | STT: local or cloud, and the privacy trade-off accepted | Phase 5 | **Resolved — local, faster-whisper.** The audio never leaves the machine, and the model runs on CPU. The privacy trade-off is therefore no trade-off. |
| 9 | Whether CASPER may run scheduled/background tasks while idle | Phase 6 | Open |
| 10 | Desktop automation depth in v1 (app launch only, or full UI control) | Phase 6 | Open |
| 11 | Whether a local HTTP API is exposed for external tools (e.g. MCP servers) | Phases 3, 6 | **Partly resolved — a loopback API now exists for the HUD (D28).** It is token-guarded, binds to `127.0.0.1` only, and is not an MCP server. Whether it becomes a general external interface is still open. |
| 12 | Git hosting and backup policy for the repository and its local data | Phase 1 | **Partly resolved — D3, Git initialised; hosting and backup still open** |
| 13 | Whether Python can carry the desktop-automation requirements, or whether D1 must be revisited | Phase 6 | Open — revisit if accessibility APIs prove unworkable from Python |
| 14 | Should the local stores be encrypted at rest, and if so, how are the keys managed? | Phase 8 | **Open — deferred with the limitation documented (D23).** The stores are plaintext today. The threat model is local access, not a remote attacker; the mitigation available now is `conversation_logging: false`. Encryption needs a threat model and a key-management answer first — SQLCipher is a native dependency (D2), and application-level envelope encryption changes the stores' read path. ROADMAP.md task 8.12 carries it. |

---

## 13. Consistency

- Identity, personality, and principles: [CASPER.md](CASPER.md) §4–§10.
- Implementation order and phase status: [ROADMAP.md](ROADMAP.md).
- Every capability named in this document corresponds to a roadmap phase, and every roadmap phase names the subsystems it introduces.
- Two exceptions to the phase mapping, both deliberate: **Phase 0** introduces no runtime subsystem (it produces the plan), and **Security & Privacy** (§3.19) is cross-cutting — its controls land in Phase 1 (credentials, logging redaction) and are completed in Phases 3, 6, and 8 (audit, permission enforcement, review).
- This document describes intent. If the code and this document disagree, the code is wrong — or this document is stale, and one of the two must be corrected in the same change.

---

*CASPER — Architecture blueprint. Design intent; the Phase 1 core runtime, the Phase 2 conversation and routing slices, and the Phase 4 memory and conversation subsystems are implemented and tested.*
