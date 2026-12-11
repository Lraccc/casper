# CASPER

A personal AI ecosystem — named in honor of a late dog.

CASPER is not a chatbot with a microphone bolted on. It is meant to become a
persistent, always-available layer over the owner's machine: something that
hears, understands, remembers, and acts with permission.

**Status: early.** The project is at Phase 2 of 9. The core runtime, the
provider adapter and the conversation engine exist and are tested; there is no
conversation memory, no voice, and no automation yet.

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
the web with sources, and shows you what it did — with no voice and no access
to your files. It is a vertical slice across phases 2, 4, 6 and 7 rather than
finishing any one phase first.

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
```

Run the tests:

```bash
pytest
```

## Layout

```
casper/
  cli.py            the `casper` command
  core/
    config.py       two-tier configuration (TOML system config, JSON settings)
    credentials.py  OS credential store — never a file or a log
    errors.py       the error taxonomy
    lifecycle.py    core application and subsystem registry
    logging.py      structured logs, correlation IDs, secret redaction
    models.py       core domain types
  conversation/
    engine.py       conversation state: context assembly, streaming, history
    prompt.py       CASPER's identity, as the model sees it
  providers/
    base.py         the provider contract
    openai_compat.py  thin adapter over the OpenAI-compatible chat API
tests/              one module per core area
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
| `/status` | show the provider, model and conversation length |
| `/exit` | leave CASPER (Ctrl+C does the same) |

A failed request is reported and the session continues — the conversation is
never left half-written.

**What the session is not.** The context lives in memory for the lifetime of
the process: it is not saved, and it does not survive a restart. That is Phase
4's memory work, not this one. CASPER also has no voice, no tools, no web
access and no access to your files yet — and its system prompt tells the model
so, rather than letting it imply otherwise.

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
