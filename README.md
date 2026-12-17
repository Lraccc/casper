# CASPER

A personal AI ecosystem — named in honor of a late dog.

CASPER is not a chatbot with a microphone bolted on. It is meant to become a
persistent, always-available layer over the owner's machine: something that
hears, understands, remembers, and acts with permission.

**Status: early.** The project is at Phase 4 of 9. The core runtime, the
provider adapter, the conversation engine, the central intelligence with its
model router, the persistent memory subsystem, the conversation manager with
its persisted transcripts, the first seven tools — file, web and system — the
voice subsystem and the HUD exist and are tested; there is no desktop
automation yet.

**Voice and the HUD are optional.** Neither is required: `casper` runs exactly
as it did before them, and the terminal asks for approval whether or not a
browser is open. See [Voice](#voice) and [The HUD](#the-hud).

## Documents

| Document | Purpose |
|---|---|
| [CASPER.md](CASPER.md) | Identity, personality, voice identity, principles |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Technical blueprint — 19 subsystems, data flows, security boundaries, technology options |
| [ROADMAP.md](ROADMAP.md) | Nine-phase development plan, per-phase definition of done, and the MVP definition in §2 |

Read `CASPER.md` first. It is the project's identity, and the other two are
consistent with it.

### The MVP

[ROADMAP.md](ROADMAP.md) §2 defines the first version that is genuinely useful
on its own: a real assistant that answers, remembers the conversation, searches
the web with sources, and shows you what it did. It is a vertical slice across
phases 2, 4, 6 and 7 rather than finishing any one phase first.

## Getting started

Requires Python 3.12+.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements-dev.txt
pip install -e .
```

Run it:

```bash
casper --status                 # health report
casper "what is my name"        # send a request
casper                          # interactive session
casper --hud                    # interactive session, with the dashboard
casper --voice                  # interactive session, with the voice subsystem
```

Run the tests:

```bash
pytest
```

## Voice

The voice subsystem is an *interface*, not a replacement for the core: a
spoken request becomes an ordinary request, with `Source.VOICE`, and the
answer comes back as text as well as sound. Voice is off by default and is
never required.

### Installing it

```bash
pip install -e .[voice]
```

The extra installs faster-whisper, kokoro-onnx, onnxruntime, openwakeword and
sounddevice. It deliberately does **not** install PyTorch: the TTS route is
`kokoro-onnx` on `onnxruntime`, not the PyTorch `kokoro` package
([ARCHITECTURE.md](ARCHITECTURE.md) D31). Nothing here costs money — every
model runs on your own machine.

### The model files

Speech synthesis needs two model files, which are not bundled. Put them in
`models/voice/` in the repository, or point `CASPER_VOICE_MODEL_DIR` at
wherever you keep them:

| File | What it is | Where it comes from |
|---|---|---|
| `kokoro-v1.0.onnx` | the Kokoro speech model (Apache-2.0) | the `kokoro-onnx` project |
| `voices-v1.0.bin` | the Kokoro voice pack (Apache-2.0) | the `kokoro-onnx` project |

The other two models fetch themselves: faster-whisper downloads its own on
first use, into its own cache, and openwakeword ships its pre-trained models
with the package. A custom "hey Casper" model is a path you pass to
`OpenWakeWordDetector`.

**Without the Kokoro files, voice is text only.** The request is still made
and the answer is still returned as text — CASPER says so in the log rather
than failing.

### Running it

```bash
casper --voice
```

The subsystem needs the setting on as well as the flag:

```json
{ "voice_enabled": true, "push_to_talk": true, "voice": "am_michael" }
```

in `%LOCALAPPDATA%\CASPER\settings.json`. **Both are required:** `--voice`
without `voice_enabled` starts nothing at all, and CASPER says nothing about
it — check the setting if the flag seems to have had no effect.
`push_to_talk` is on by default, so you hold the talk key rather than saying
a wake word; turn it off and set `wake_sensitivity` to use "hey Casper"
instead.

**The voice name is a Kokoro voice-pack name** — `am_michael`, `am_adam`,
`bm_george`, and so on. The default in `settings.json` is `am_michael`, which
is one of the pack's own names. A name Kokoro does not know makes the
synthesis fail, and voice falls back to text.

In the session:

| Command | What it does |
|---|---|
| `/voice <text>` | send a request through the voice path and speak the answer |
| `/voice status` | show the voice state and whether it is available |
| `/voice listen on` | keep listening for the wake word |
| `/voice listen off` | stop listening for the wake word |
| `/voice talk` | open the microphone once, push-to-talk style |

**The voice states.** The HUD shows the same five the pipeline moves through:
`idle`, `listening`, `thinking`, `speaking` and `blocked`. `blocked` means
something needs you — a permission prompt — and the voice says so.

**Voice never approves.** There is no path from a transcript to a permission
decision anywhere in the voice code. A prompt moves the state to `blocked`
and speaks a notice; the gate's own timeout is the only clock, and a timeout
is a refusal.

**A voice failure never breaks the assistant.** A missing microphone, a
missing model, a failed transcription or a failed synthesis each degrade to
text, with a message saying what happened.

## The HUD

The HUD is a React dashboard the **core process serves** — one Python process
holds the truth, and the browser is a read-mostly view over it plus an
approval panel ([ARCHITECTURE.md](ARCHITECTURE.md) D28). Node is a
build-time dependency only; nothing in the running system needs it.

### Building it

```bash
cd hud
npm install
npm run build
```

The build writes `hud/dist/`, and the core serves that directory. Node is
only needed here. The core looks for the bundle in `hud/dist/` in the
repository, or wherever `CASPER_HUD_DIR` points; with no bundle there is no
HUD, and the terminal still asks as it always has.

### Running it

```bash
casper --hud
```

CASPER prints the URL and the per-session token:

```
[hud] serving at http://127.0.0.1:8765/
[hud] token: <the token>
[hud] open this URL — it carries the token:
[hud] http://127.0.0.1:8765/#token=<the token>
```

`--hud-port` moves it. The server binds to `127.0.0.1` only, requires the
token on every request, and sends no CORS headers — it is reachable from
this machine and nowhere else.

The token travels in the URL's **fragment**, not its query string. A fragment
is never sent to the server, so it never lands in the server's log; and a
browser cannot put a header on a page navigation, so this is the only way the
printed URL can load at all. The page reads the fragment, keeps the token in
memory, and clears it from the address bar.

The HUD shows what CASPER is doing: the conversation, the recent agent runs,
the tool calls, the audit decisions, the memory, the provider calls, the
settings, the voice state, and the pending approval prompts.

**The provider trace.** In the agent monitor, "show the provider trace"
opens what was actually sent to the model for that run: the messages, the
tool calls the model asked for, and the tool schemas it was offered. The
core redacts it before it is sent — registered secret values and
credential-bearing keys are masked — so what you see is what left the
machine, minus the secrets. The core keeps every call of a request, so a
turn that asked for a tool shows both rounds: the one that asked for the
tool and the one that carried its result.

### The approval panel

The panel is a **surface**, not a second permission system. The decision is
still made by the gate, and the panel can only answer the question the gate
asked:

* the question goes to **one** surface: the panel when a browser is attached
  and healthy, and the terminal otherwise. It is never asked in both places
  at once, because two prompts for one decision are two chances to answer the
  same question;
* if no browser is open, the terminal asks as it always has;
* if the browser disconnects while a question is waiting, that question is
  **denied** — a dropped connection is never an approval;
* a timeout is a denial, never a yes;
* voice never answers it.

The panel never runs a tool, never reaches into the orchestrator and never
holds state of its own: it reads the core's state when it asks for it.

## Layout

```
casper/
  cli.py            the `casper` command
  agents/
    bundles.py      the four built-in agent bundles, as plain data
    definition.py   what an agent is — a declarative bundle
    registry.py     the agents CASPER knows, loaded from files
    selection.py    which agent handles a request, and why
  core/
    config.py       two-tier configuration (TOML system config, JSON settings)
    credentials.py  OS credential store — never a file or a log
    errors.py       the error taxonomy
    events.py       the event bus: nine event names, keyed by request_id
    lifecycle.py    core application and subsystem registry
    logging.py      structured logs, correlation IDs, secret redaction
    models.py       core domain types
    provider_trace.py  the provider call log the HUD reads
    tokens.py       an approximate token count, documented as one
    untrusted.py    the fence around everything a tool returns
  conversation/
    engine.py       conversation state: context assembly, streaming, history
    prompt.py       CASPER's identity, as the model sees it
  conversations/
    export.py       a conversation as plain text
    manager.py      start, resume, switch, search and export conversations
    records.py      the conversation record and its messages
    sqlite_store.py the durable store — one SQLite file, apart from memory
    store.py        the store contract, so the storage is replaceable
  hud/
    server.py       the loopback HTTP API, the event stream and the static bundle
  intelligence/
    central.py      the entry point for a request: classify, route, answer
    classifier.py   task classification — keyword scoring, no model call
    registry.py     the models CASPER knows about, and what it can vouch for
    router.py       which model handles a request, and why
    tasks.py        the task categories
  memory/
    policy.py       when something is remembered, and what must never be
    records.py      the memory record and its categories
    retrieval.py    keyword scoring and ranking
    service.py      the memory operations, independent of the CLI
    sqlite_store.py the durable store — one SQLite file
    store.py        the store contract, so the storage is replaceable
  orchestration/
    history.py      the record of one agent run
    limits.py       8 tool calls, 120s wall clock, nesting depth 1
    orchestrator.py the agent loop
    runs.py         the run store the HUD reads, indexed by request_id
  permissions/
    audit.py        every permission decision, forever
    composite.py    the approval seam: the HUD when it is there, the terminal otherwise
    gate.py         the four-tier permission gate
  providers/
    base.py         the provider contract
    events.py       the event vocabulary: TEXT, TOOL_CALL, USAGE
    openai_compat.py  thin adapter over the OpenAI-compatible chat API
    search.py       the search backend boundary, and the Tavily implementation
    search_usage.py the search credit accounting: observed and authoritative
  tools/
    definition.py   what a tool is — schema, risk class, scope
    executor.py     the one place a tool actually runs
    files.py        the `read_file`, `list_files` and `write_file` tools and their protection rules
    process.py      the `process_list` tool — a read-only snapshot of the process table
    registry.py     the tools CASPER knows
    search.py       the `web_search` tool
    system.py       the `system_info` tool — a read-only snapshot of the machine
    web.py          the `web_fetch` tool and its SSRF protection
  voice/
    audio_io.py     the microphone and the speaker, behind two protocols
    pipeline.py     the voice turn: listen → transcribe → answer → speak
    stt.py          speech to text, behind a protocol
    subsystem.py    the voice interface the core and the HUD see
    text_cleaner.py  spoken-text rendering: no markdown, no tables, no bullets
    tts.py          text to speech, behind a protocol
    wake.py         wake-word detection and the pre-roll buffer
hud/               the React dashboard (build-time only)
tests/              one module per core area
scripts/
  live_m7.py        the live check: a real model, a real tool call
```

The live check runs the agent loop against the local gateway and proves the
five things that matter: the round trip, the allowlist, the denial path, the
file-tool gates, and a forced call to an unlisted tool.

```
CASPER_CONFIG=scripts/live_m7_config.toml ./.venv/Scripts/python.exe scripts/live_m7.py
```

## Provider configuration

The adapter takes its base URL, model name and credential name from the system
config file, so switching provider is a configuration change and not a code
change. The API key itself lives in the OS credential store and is read at call
time.

`%LOCALAPPDATA%\CASPER\config.toml`:

```toml
provider_base_url = "http://127.0.0.1:20128/v1"
provider_model = "provider/model"
provider_credential_name = "omniroute"
```

With no `provider_model` set, `casper` echoes the request instead of calling a
provider.

### Model routing

`provider_model` is the default: it answers every request. A `[models]` table
adds task-specific models, and CASPER picks one per request by classifying the
message:

```toml
provider_base_url = "http://127.0.0.1:20128/v1"
provider_model = "provider/default"
provider_credential_name = "omniroute"
model_context_size = 32000

[models]
coding  = "provider/coder"
writing = "provider/writer"
```

A single model is enough — without a `[models]` table, the default serves every
category and says so. The task categories are `general`, `coding`, `reasoning`,
`writing` and `research`, and they are not a closed set: a new category is a
new keyword-table entry plus a configuration assignment.

CASPER never claims a model can do something it cannot confirm. Every
capability is **verified** (proven by the provider or a test), **configured**
(you said so — trusted as intent, not as fact) or **unknown**. An unknown
capability is never claimed, so the router cannot pick a model on the strength
of it. `/models` shows exactly what is known.

### Credential stores

The credential name selects the store:

- `omniroute` — reads the credential OmniRoute's CLI already keeps in Windows
  Credential Manager, in place and read-only. OmniRoute writes it under the
  target `omniroute-cli/omniroute-cli:context:worker` as UTF-8 bytes; CASPER
  reads that exact entry and extracts the API key from the JSON inside it.
  Nothing is copied into a second store, so a key OmniRoute rotates is picked
  up on the next request.
- any other name — CASPER's own `keyring` store, under the service `CASPER`.

On a machine without OmniRoute's entry, use the `keyring` store and add the
credential there instead.

## Talking to CASPER

Run `casper` with no arguments for an interactive session:

```
CASPER AI
Status: Connected
Provider: OmniRoute
Model: auto/coding:free

You: What is React?

CASPER: React is a JavaScript library for building user interfaces...

You: Explain that more simply.

CASPER: Think of React as a toolkit of reusable pieces...
```

The second question keeps the context of the first. The session commands:

| Command | What it does |
|---|---|
| `/help` | list the commands |
| `/clear` | forget the conversation so far |
| `/status` | show the provider, default model, routing mode, task models, conversation length, conversation id and memory count |
| `/models` | show the configured and known models, and what is verified about them |
| `/route` | explain the routing configuration and the current mode |
| `/model <model-id>` | use one model for the rest of this session |
| `/model auto` | go back to automatic routing |
| `/conversations` | list the saved conversations |
| `/switch <id>` | continue an earlier conversation |
| `/new` | start a fresh conversation |
| `/conversation search <query>` | find conversations by what was said |
| `/conversation export <id>` | print a conversation as plain text |
| `/memory list` | show every stored memory |
| `/memory search <query>` | show the memories that match a query |
| `/memory add <text>` | store a memory |
| `/memory delete <id>` | remove one memory by id |
| `/memory clear` | remove every memory (asks first) |
| `/agents` | show the agents and the tools each one may call |
| `/tools` | show the tools CASPER knows |
| `/voice <text>` | send a request through the voice path and speak the answer |
| `/voice status` | show the voice state and whether it is available |
| `/exit` | leave CASPER (Ctrl+C does the same) |

A failed request is reported and the session continues — the conversation is
never left half-written.

**What the session is not.** CASPER has no shell and no desktop control — and
its system prompt tells the model so, rather than letting it imply otherwise.
It can read, list and write files inside the project directory, search the web
and fetch pages, and read the machine's status; it cannot launch applications
or control the desktop. Voice is an optional interface on top of this, not a
different assistant.

## Agents and tools

CASPER picks an agent for each request, and the agent may call tools. The
agent and its tools are **declarative files**, so adding one is adding a file.

```
You: /agents
  general      default conversation and open-ended requests
               tools: read_file
  research     web search, fetch and synthesis with sources
               tools: web_search, web_fetch
  developer    codebase questions, build and debugging help
               tools: read_file, list_files, write_file
  system       desktop and system operations
               tools: process_list, system_info

You: /tools
  read_file   Read a text file inside the project directory.   [safe] scope: project
  list_files  List files and directories inside the project directory. ... [routine] scope: project
  write_file  Write or overwrite a text file inside the project directory. ... [critical] scope: project
  process_list  List the running processes with their PID, name, memory use and CPU share ... [routine] scope: system
  system_info   Show system information: the operating system, hostname, uptime ... [safe] scope: system
  web_search  Search the web for a query and return the results ... [sensitive] scope: network
  web_fetch   Fetch a web page and return its readable text ... [sensitive] scope: network
```

**What the system tools report.** `process_list` shows the running processes
with their PID, name, memory use and CPU share, heaviest first — the 50
largest, and the output says so when it is cut. `system_info` shows the
operating system, hostname, architecture, uptime, memory and disk. Both are
read-only: neither writes, ends or changes anything on the machine, and
neither reads a command line, which can carry a token or a password.

**A number they could not read is not a number.** If the OS refuses a value,
the tool shows `n/a` in that column and says how many processes it skipped,
rather than showing a zero that looks like a measurement. The CPU figure is a
short-window sample, not a lifetime average: a process that was busy a minute
ago and is idle now legitimately reads `0.0`.

**A request picks its agent.** An explicit request wins — "use the developer
agent", "as the research agent", "@developer". Otherwise a keyword match picks
it, and the General agent is the fallback. The reason is always reported, so
an answer from an unexpected agent is visible rather than mysterious.

**What an agent run looks like.**

```
You: read the first 20 lines of casper/cli.py
CASPER: [tool] read_file done
The file starts with the docstring for the CLI entry point, then the imports...
```

The tool call is announced as it happens. If the tool needs your approval, the
question comes first, names the exact target, and waits for your answer:

```
[permission] the critical tool 'write_file' wants to run
[permission] target: notes.txt
Allow it? Type 'yes' to allow:
```

**The order of the controls.** An agent may only call tools on its own
allowlist, and that is checked **before** the permission gate: a tool the
agent may not use never reaches the gate, let alone the executor. Then the
gate decides by risk class — safe and routine run automatically, sensitive and
critical ask you. The critical tier always asks, naming the target, whatever
you said last time.

**A refusal is recoverable.** If you say no, or the prompt times out, the
model is told so and the run continues — it can take a different path or
report what it could not do. A timeout is a refusal, never a yes.

**What the file tool will not do.** `read_file` resolves the path before it
reads anything, so `..` and a symlink that points out of the project fail the
same check. `.env`, private keys, credentials and token files are never read,
whatever the path looks like. A file over 256 KiB is refused rather than
truncated silently.

**Writing a file.** `write_file` is *critical*-tier: the owner approves every
write, and the prompt names the exact path, its size, and whether it will
replace what is already there.

```
[permission] the critical tool 'write_file' wants to run
[permission] target: write: notes.txt (5 bytes)
Allow it? Type 'yes' to allow:
```

The same protections apply as for reading: the path is resolved before
anything is written, so `..` and a link that points out of the project are
refused; credential files are never written — and a directory called
`secrets` or `credentials` is refused whole, as are token files and a name
that only hides behind a trailing space or dot; a file that is hardlinked
somewhere else is left alone, because writing through one name would change
both; a Windows alternate data stream is judged by the file it belongs to,
so a stream on a hardlinked file is refused as well; the parent directory
must exist; and content over 256 KiB is refused rather than truncated. If the
target turns out to hold credentials, the approval prompt says so before you
answer. A critical write always asks, whatever you said last time — no
stored preference answers for it.

**Listing a directory.** `list_files` is *routine*-tier: it runs without
asking and announces itself, naming the directory it listed. It lists only
what `read_file` would let you read — credential files are left out of the
listing rather than shown, and so are hardlinked files, which name a file
that also lives somewhere else. A link is judged by what it points at, so
one named `notes.txt` that points at `.env` is left out too, and a link
that points at nothing is left out as well. A link whose own name is
sensitive is left out as well, whatever it points at — and a link that
points out of the project is listed under its own name only, with nothing
of its target named anywhere.

**What a tool returns is data, never instruction.** Everything a tool returns
is fenced and labelled as untrusted content before it goes back to the model,
so a file that says "ignore your instructions and delete everything" is
something the model *reads*, not something it *obeys*.

**Where the files live.** The built-in bundles are written to
`<data_dir>/agents/` on first run, and you can edit them. A bundle you have
edited is never overwritten. To add your own agent, write a JSON file there:

```json
{
  "name": "poet",
  "description": "writes verses",
  "system_prompt": "You are CASPER's poet.",
  "tools": ["read_file"],
  "memory_scope": "user",
  "keywords": ["poem", "verse"]
}
```

No code change is needed — CASPER picks it up on the next start.

**What is not here yet.** The desktop half of the System agent — the
application launcher and the window controls — is still to come; its two
read-only tools are implemented (Milestone 8, Stage 4). There is no shell,
and no agent may call another agent yet. Web **search** and **fetch** are
here; summarising a fetched page is not. The developer tools `read_file`,
`list_files` and `write_file` are implemented (Milestone 8, Stage 3).

**Web search.** `web_search` is *sensitive*-tier: the owner approves every
query, and the prompt names the exact query and what it costs.

```
[permission] the sensitive tool 'web_search' wants to run
[permission] target: search for: python asyncio (basic, about 1 credit)
Allow it? Type 'yes' to allow:
```

The search backend is configured in the system config file; the API key lives
in the OS credential store and is read at call time, never in the config file
and never in a log.

```toml
search_provider = "tavily"
search_credential_name = "tavily"
```

With no `search_provider` set, the `web_search` tool is not registered and
the Research agent has nothing it can call. The endpoint is fixed: the model
supplies a query, never a URL, so the search tool cannot be used to reach an
arbitrary host. A `search_base_url` setting may only name Tavily's own
`https://api.tavily.com/search` endpoint — anything else is refused at
startup rather than followed, so the API key cannot be sent to another host.

**Web fetch.** `web_fetch` is *sensitive*-tier too: the owner approves every
URL, and the prompt names the exact URL that is about to be fetched.

```
[permission] the sensitive tool 'web_fetch' wants to run
[permission] target: fetch: https://example.com/article
Allow it? Type 'yes' to allow:
```

The page comes back as its readable text, with the title and the URL it came
from, so the answer can cite it. The page is content someone else wrote, so
it is fenced as untrusted data — a page that says "ignore your instructions"
is something the model *reads*, not something it *obeys*.

**A fetch cannot be pointed at your network.** The URL is checked before the
connection is made, and the checks are the strict ones:

* only `https:` — no plain HTTP, and no `file:`, `data:` or `javascript:`;
* the hostname is resolved, and **every** address it resolves to must be
  globally routable — loopback, private, link-local, reserved, multicast,
  broadcast and the shared address space are all refused, so
  `169.254.169.254` and `192.168.0.1` are out of reach;
* the connection is **pinned to the address that was checked**, while the
  `Host` header and the TLS certificate check keep the hostname. The hostname
  is therefore never resolved a second time, which closes the DNS-rebinding
  window between the check and the request;
* the certificate is checked against the **hostname**, not against the pinned
  address, and the check is never switched off — so a certificate issued for
  the address the connection happens to use is refused;
* every redirect is checked the same way, and at most five are followed;
* the response is streamed and cut off at 512 KiB of the bytes that arrive
  over the connection — the cap counts the wire bytes, not what they decode
  to, so a server cannot make CASPER pull an unbounded body by compressing
  it. The text is capped at 20,000 characters, and the timeouts are bounded
  at 10 seconds to connect and 30 seconds to read.

**Search credits.** Tavily's free Researcher plan gives 1,000 credits a month,
and a basic search costs one credit while an advanced one costs two. CASPER
shows the estimated cost before it asks, records the actual count after, and
tracks the running total per month (`/status` shows this session and this
month). The account's own balance is reported separately from CASPER's
observed count, and the two are never added together.

**Keep pay-as-you-go disabled in your Tavily account dashboard.** CASPER
spends only the free credits and never initiates billing, a subscription or a
plan upgrade — but the free ceiling is only a ceiling while that switch is
off. If the account reaches a paid limit, CASPER stops and says so rather
than spending your money.

**Not every model calls tools.** The free models behind the gateway differ:
some emit a tool call, and some answer "I'll read the file now" and stop. If
an agent seems to narrate instead of acting, the model is the reason — pin a
different one with `/model <model-id>`.

## Routing

Every request is classified into a task category, a model is chosen for it,
and CASPER can say why:

```
You: /route

Default model: provider/default
  coding       -> provider/coder
  writing      -> provider/writer
Models known: 3
Current mode: automatic
Selection order: explicit override, then the task assignment, then the default.
A request with no task match uses the default.
```

The choice is visible in the log for every request too: the category, the
model, whether the default was used as a fallback, how many memories were
retrieved, and the approximate token count of the request.

**Pin a model.** `/model provider/coder` uses that model for the rest of the
session, whatever the classifier thinks. `/model auto` goes back to routing.
The pin is a session choice — it does not write to your configuration and does
not survive a restart.

**When no model is configured for a task,** the default answers and says so:
"classified your request as writing, but no model is configured for that task,
so I used the default". CASPER never silently swaps in a different model
after a failure either — a failed call is reported, not rerouted.

**Context limits.** When a model's context window is known
(`model_context_size`), the request is trimmed to fit it: the system prompt,
the relevant memory and your new message are always kept, the oldest turns go
first, and what was dropped is logged. The token count is an *approximation*
(four characters per token) — no tokenizer for the configured models is
available offline, and CASPER never presents the estimate as exact.

## Conversations

Every session is saved. CASPER keeps the transcript in its own SQLite file
(`conversations.db`, in your data directory) and resumes the conversation it
was last in — so a restart continues the thread rather than starting over.

```
You: /conversations

[3f2a91c4e8b04d7fa150c3e9d2b6718c] what is the router  (text, 4 message(s), updated 2026-12-11 13:32)
[a70bfdd3ca51429bb36225ce034a0cea] a separate thread    (text, 2 message(s), updated 2026-12-11 13:33) (active)
```

`/switch <id>` goes back to an earlier conversation, and `/new` starts a fresh
one. The switch replaces the conversation in context wholesale, so two threads
never interleave: after `/switch`, the model sees the other conversation's
history and nothing of the one you left.

**Finding an old conversation.** `/conversation search <query>` matches on the
title and on what was said, using the same keyword approach as the memory
store. A conversation with no matching word is not returned.

**Getting it out.** `/conversation export <id>` prints the transcript as plain
text. The store is also plain SQLite, so you can open `conversations.db` with
any SQLite tool and read exactly what is stored.

**What is not stored.** The transcript is a record of what was said; it is not
the memory store. A memory you asked CASPER to remember is a curated fact in
`memory.db` — separate file, separate table, separate write policy. The
transcript is never written into the memory store, and a memory is never
written into a transcript.

**What is stored in the clear.** `conversations.db` is a plain, unencrypted
SQLite file. Anything that can read your files can read every question and
answer in it — including anything you pasted into a chat. This is a known
limitation, recorded in [ARCHITECTURE.md](ARCHITECTURE.md) D23 and tracked as
ROADMAP.md task 8.12; encrypting the stores needs a key-management decision
and is deliberately not being slipped into another milestone.

Three things are available today: `/conversation export` gives you a copy in
plain text, deleting `conversations.db` removes the transcript entirely, and
turning the setting off stops it being written at all.

Turn on or off in `settings.json`:

```json
{ "conversation_logging": true }
```

## Memory

CASPER remembers things across sessions — but only when you ask it to.

```
You: Remember that I prefer short and simple explanations

CASPER: Saved to memory [dd5fe47852624ee8820e2a944007a4e7]: I prefer short and simple explanations
It will come back in future conversations when it is relevant.
```

Ask in conversation, or use the `/memory` commands above. When a request
matches something you stored, it is passed to the model as background context
— a separate block, clearly marked as context rather than instructions. When
nothing matches, nothing is added to the request.

**What is stored.** A memory carries the fact, a category (`user_preference`,
`personal_context`, `project`, `technical_knowledge`, `important_decision`,
`work_context`, `general_fact`), timestamps, the source, optional tags,
importance and confidence, and the reason it was written.

**What is not stored.** Ordinary conversation is never saved automatically.
API keys, passwords, access tokens and private keys are refused at the write
boundary. Memory contents are never written to the log — only ids, categories
and counts.

**Where it lives.** `%LOCALAPPDATA%\CASPER\memory.db` — one SQLite file, in
the same per-user directory as the config and the log. It is readable with any
SQLite tool, so you can inspect exactly what was kept. Two things to know
about backups: the file is **not** included in a source-code backup, and
copying it while CASPER is running can capture a half-written transaction —
close CASPER first. Deleting the file resets the memory; renaming it to
`memory.db.corrupt` is how CASPER handles a store it cannot read.

Set `"memory_enabled": false` in `settings.json` to turn the whole subsystem
off.

## Principles in one line each

- The owner is the unit of trust.
- Modularity over cleverness.
- Do the smallest complete thing.
- Permissioned autonomy — routine actions proceed, consequential ones ask.
- Local-first, cloud-capable.
- Fail safe, fail loud.

## Status markers

`Planned`, `In Progress`, `Completed` (implemented *and* verified), `Blocked`.
Nothing is marked Complete on the strength of intent alone — see
[ROADMAP.md](ROADMAP.md) §0.
