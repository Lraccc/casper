# CASPER

A personal AI ecosystem — named in honor of a late dog.

CASPER is not a chatbot with a microphone bolted on. It is meant to become a
persistent, always-available layer over the owner's machine: something that
hears, understands, remembers, and acts with permission.

**Status: early.** The project is at Phase 1 of 9. The core runtime exists and
is tested; there is no AI model, no voice, and no automation yet.

## Documents

| Document | Purpose |
|---|---|
| [CASPER.md](CASPER.md) | Identity, personality, voice identity, principles |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Technical blueprint — 19 subsystems, data flows, security boundaries, technology options |
| [ROADMAP.md](ROADMAP.md) | Nine-phase development plan with per-phase definition of done |

Read `CASPER.md` first. It is the project's identity, and the other two are
consistent with it.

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
casper                          # interactive prompt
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
tests/              one module per core area
```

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
