# CASPER — Technical Architecture

> Blueprint of how CASPER is intended to work. This document describes a **target architecture**, not an implemented system. Nothing here has been built yet.

---

## 0. How to Read This Document

| Marker | Meaning |
|---|---|
| **Decision** | A choice that has been made and should be respected. |
| **Recommendation** | A proposed option, with alternatives and trade-offs. Not binding until approved. |
| **Assumption** | A working premise used for planning. May be wrong; verify before building on it. |
| **Open question** | Requires the owner's approval or a decision. Listed in §12. |

The core stack is decided — see §0.1 (D1–D12, D7a). §10 presents the candidates that were evaluated, with the recommendation recorded for each; the parts of §1–§11 that depend on an option still undecided (§12) stay stack-neutral on purpose.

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
    CI --> CE
    CE --> MR
    MR --> P1 & P2 & P3
    CE --> AG
    AG --> ORCH
    ORCH --> EXEC
    CE --> CM
    CM --> STM & LTM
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
| Central Intelligence | Conversation Engine, Tool Executor (via requests), Logging | Model providers directly |
| Model Router | AI providers, Logging, Conversation Engine (results only) | Memory, Tools, OS |
| Conversation Engine | Model Router, Conversation Manager, Agent Registry | OS, providers |
| Conversation Engine (current) | The `Provider` abstraction, and nothing else | Vendor SDKs, config, terminal |
| Agent Orchestrator | Agent Registry, Tool Executor, Conversation Manager, Model Router | OS directly |
| Tool Executor | OS, Permissions, Logging | Model providers, Memory |
| Memory (short/long term) | Conversation Manager, Logging | Model providers, OS |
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

**Responsibility.** Choose *which* model handles a request.

Selection signals, in priority order:

1. **Explicit override** — the user or the calling agent pinned a model.
2. **Agent default** — a specialized agent declares its preferred model tier.
3. **Task classification** — conversation, extraction, tool use, long-horizon reasoning, or trivial command.
4. **Capability check** — the candidate must support the features the request needs (tool use, streaming, large context).
5. **Policy filter** — privacy rules may forbid sending the request to a particular provider.
6. **Cost/latency tiebreak** — among equally capable candidates, prefer the cheaper or faster one.

**Fallback.** On `RateLimited`, `Unavailable`, or `Refused`, retry on the next candidate in the chain. The chain is explicit and configured, not implicit. A refusal is *not* a provider failure and must never trigger an automatic reroute — it is a user-facing answer.

**Important behavioural note.** A router that silently downgrades a model changes what the user gets without telling them. The chosen model, and any fallback that occurs, are surfaced in the log and shown in the UI.

### 3.4 Central Intelligence

**Responsibility.** The single entry point for "CASPER has been addressed and must respond."

1. Receives a normalized request (text, with optional intent, priority, and source).
2. Determines whether the request is conversational or a task requiring an agent.
3. For conversational turns, delegates to the Conversation Engine.
4. For task-shaped requests, selects or spawns the appropriate agent via the Orchestrator.
5. Receives the final response, applies the voice/response policy, and returns it to the caller (UI or TTS).
6. Records the exchange in the Conversation Manager.

It holds no provider-specific logic and no OS access. That is what makes it testable without a microphone, a network, or a model.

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
| **System** | Desktop and system operations | App launcher, window control, system status | Mid tier |

**Design rule.** An agent is a *declarative* bundle — name, prompt, tool allowlist, model preference, memory scope. Agents that need new behaviour get a new bundle, not a new subsystem.

### 3.6 Agent Orchestration

**Responsibility.** Run agents: allocate context, execute tool calls under permission, handle loops, timeouts, and failures, and report back.

- Registers and resolves agents by name and capability.
- Builds the agent's context from memory + conversation, within a token budget.
- Executes the tool-call loop: model proposes a tool → permission gate → executor runs it → result returns to the model → repeat until the agent answers or a limit is hit.
- Enforces per-agent limits: max tool calls, wall-clock timeout, max depth for nested agents.
- Aggregates sub-agent output into a single final answer for the Central Intelligence.

**Guardrails.** No agent may call another agent without a depth limit. No agent inherits tools it did not declare. A tool call the permission gate rejects returns an error to the model as a tool result rather than aborting the run — the model can then choose a different path or report the blockage.

### 3.7 Conversation Management

**Responsibility.** Own the shape of a conversation: turns, participants, source (voice/text/agent), and state.

- Maintains the active conversation, its ordered turn list, and its participants.
- Assembles the context window for a model call: system/persona prompt, recent turns, retrieved long-term memory, tool results.
- Trims or summarizes when the context grows beyond the model's window, and records what was dropped so it is not silently lost.
- Supports multiple concurrent conversations (voice, text UI, background agent runs) without mixing their histories.

**Separation from memory.** The Conversation Manager holds *what was said*. Memory holds *what is known*. They are separate stores with different lifecycles.

### 3.8 Short-Term Memory

**Responsibility.** Working context for the current session.

- The recent-turn buffer plus any derived working state (entities under discussion, pending tool results, temporary variables).
- Scoped to a session and evicted when the session ends or the buffer overflows.
- In-process by default; no persistence required.

### 3.9 Long-Term Memory

**Responsibility.** Durable knowledge that should outlive a session.

Proposed content types:

| Type | Example | Lifetime |
|---|---|---|
| **Preference** | "I prefer British English." | Persistent |
| **Project** | "The `casper` project is a personal AI assistant." | Persistent, project-scoped |
| **Fact** | "Wakes at 07:00." | Persistent, user-scoped |
| **Episode** | "On 2026-12-08 we debugged the wake-word issue." | Persistent, time-indexed |

**Retrieval.** A query is turned into a search over the memory store, and the top-scoring items are injected into the model's context with their source and timestamp so the model can reason about recency and relevance.

**Write policy.** Memory is written when it is durable and user-relevant — not on every turn. The user must be able to see, edit, and delete every entry, and to see *why* a memory was retrieved. Writing requires either a strong signal from the conversation or explicit user instruction.

**Requirement.** Memory is local, plaintext-readable by the owner, and exportable. No opaque embedding-only store where the owner cannot inspect what was kept.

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
    participant G as Permission Gate
    participant X as Tool Executor
    participant OS as Operating System

    C->>O: Task request
    O->>R: Context + agent prompt + tool schemas
    R->>P: Model call
    P-->>R: Tool call request
    R-->>O: Tool call
    O->>G: Request approval
    alt Approved or auto-approved
        G-->>O: Allow
        O->>X: Execute tool
        X->>OS: Side effect
        OS-->>X: Result
        X-->>O: Structured result
    else Denied or timed out
        G-->>O: Deny
        O->>P: Tool result: denied
    end
    O->>R: Tool result
    R->>P: Continue
    P-->>O: Final answer
    O-->>C: Aggregated result
```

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

**Implemented today (Phase 2, conversation slice).** Steps 3–6 and the in-memory part of step 7 are implemented for the text path: the CLI hands the text to the Conversation Engine, which assembles system prompt + history + the new message, streams the answer from the provider, and commits the turn only if the stream completes. Central Intelligence classification, the Model Router, the Conversation Manager's persistence and trimming, and the voice path are not implemented yet — the CLI calls the engine directly, which is the seam the Central Intelligence will later occupy.

### 5.1 Agent execution lifecycle

```mermaid
stateDiagram-v2
    [*] --> Received
    Received --> Resolving: pick agent
    Resolving --> ContextBuilding
    ContextBuilding --> ModelCalling
    ModelCalling --> ToolCallRequested: model requests a tool
    ToolCallRequested --> PermissionCheck
    PermissionCheck --> Executing: approved
    PermissionCheck --> ModelCalling: denied, return error as tool result
    Executing --> ModelCalling: result returned
    ModelCalling --> Completed: final answer, no tool calls
    ModelCalling --> Failed: limit exceeded (tool calls, time, depth)
    PermissionCheck --> Failed: user cancelled and no fallback
    Completed --> [*]
    Failed --> [*]
```

**Limits (recommended defaults, to be confirmed):** max 15 tool calls per agent run, 5 minutes wall clock per run, agent nesting depth of 2.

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
| **User settings** (editable in the UI) | Voice selection and speed, default model, wake-word sensitivity, UI preferences, privacy toggles | `voice = "deep_male_warm"`, `wake_sensitivity = 0.7` |
| **System config** (file, restart to apply) | Provider endpoints, model names, log level, memory paths, tool allowlists | `log_level = "info"` |

**Provider configuration (D9–D10).** The v1 provider's base URL, model name and credential name are all configuration values, read at startup and never hardcoded in the adapter. The base URL and model belong in the system config; the credential is referenced by name only, and the secret itself is fetched from the OS credential store at call time. Changing provider is a configuration change, not a code change.

**Rules.** Credentials are never in either tier — they live in the OS credential store and are referenced by ID. Configuration is validated at startup, and an invalid value fails loudly rather than falling back to a silent default.

---

## 9. Observability & Diagnostics

A single correlation ID ties together one request end to end: wake event, transcript, context assembly, model call(s), tool calls, permission decisions, and the final response. This makes a bad answer traceable to a specific cause — bad transcription, bad routing, a tool that misfired, or a memory that misled.

Minimum viable diagnostics (recommended for Phase 1): structured logs with correlation IDs, a health/status view, and a per-request trace dump.

---

## 10. Technology Options

**The decided options are recorded in §0.1 (D1–D12, D7a); the rest are still open.** Each table states the candidate, what it is good at, what it costs, and — where a decision has been taken — the recommendation that was approved. Remaining decisions follow the Phase 0 evaluation in [ROADMAP.md](ROADMAP.md).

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
| **New model** | Add to provider metadata; the router picks it up. |
| **New agent** | New declarative bundle. No code in the orchestrator. |
| **New tool** | Declare name, schema, risk class, scope; implement; register. The permission gate picks it up automatically. |
| **New memory type** | New schema in the memory store. |
| **New UI surface** | New view over existing core state. |
| **New language/voice** | Voice preset with pronunciation overrides; TTS adapter. |

---

## 12. Open Questions Requiring a Decision

| # | Question | Blocks | Status |
|---|---|---|---|
| 1 | Primary implementation language and runtime (see §10.1) | Everything downstream | **Resolved — D1, Python 3.12+** |
| 2 | Core-vs-hybrid process structure, and how the UI is hosted | Phases 1, 7 | **Partly resolved — D4, single process for now; UI hosting still open** |
| 3 | Which AI providers to support in v1, and the model-routing policy | Phase 2 | **Resolved — D9–D11: one provider-agnostic adapter over the OpenAI-compatible chat API, pointed at the local OmniRoute gateway with free models; no fallback chain in v1.** |
| 4 | Local models: include at launch, or later? | Phases 2, 4 | **Resolved — D12: not at launch; revisit in Phase 4 alongside the memory store.** |
| 5 | Memory store: SQLite only, or SQLite + semantic search from the start? | Phase 4 | Open |
| 6 | TTS approach (local vs cloud) and the specific voice satisfying the identity | Phase 5 | Open |
| 7 | Wake-word engine and its licensing terms | Phase 5 | Open |
| 8 | STT: local or cloud, and the privacy trade-off accepted | Phase 5 | Open |
| 9 | Whether CASPER may run scheduled/background tasks while idle | Phase 6 | Open |
| 10 | Desktop automation depth in v1 (app launch only, or full UI control) | Phase 6 | Open |
| 11 | Whether a local HTTP API is exposed for external tools (e.g. MCP servers) | Phases 3, 6 | Open |
| 12 | Git hosting and backup policy for the repository and its local data | Phase 1 | **Partly resolved — D3, Git initialised; hosting and backup still open** |
| 13 | Whether Python can carry the desktop-automation requirements, or whether D1 must be revisited | Phase 6 | Open — revisit if accessibility APIs prove unworkable from Python |

---

## 13. Consistency

- Identity, personality, and principles: [CASPER.md](CASPER.md) §4–§10.
- Implementation order and phase status: [ROADMAP.md](ROADMAP.md).
- Every capability named in this document corresponds to a roadmap phase, and every roadmap phase names the subsystems it introduces.
- Two exceptions to the phase mapping, both deliberate: **Phase 0** introduces no runtime subsystem (it produces the plan), and **Security & Privacy** (§3.19) is cross-cutting — its controls land in Phase 1 (credentials, logging redaction) and are completed in Phases 3, 6, and 8 (audit, permission enforcement, review).
- This document describes intent. If the code and this document disagree, the code is wrong — or this document is stale, and one of the two must be corrected in the same change.

---

*CASPER — Architecture blueprint. Design intent; the Phase 1 core runtime is implemented and tested.*
