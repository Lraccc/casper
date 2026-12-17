# Crew decisions

*(The architect writes this file. One decision per entry: what was decided,
why, and what it rules out.)*

## 2026-12-15 — Voice and HUD expansion (planning phase)

**Decision.** The owner approved three architecture decisions before planning
began, and approved the Crew Folders extension for the two new teams.

1. **HUD hosting.** The **core Python process hosts the HUD**. The core
   exposes a small local HTTP API plus a real-time event stream, and serves
   the built static React SPA as static files. Node is a **build-time-only**
   tool; the shipped application is static files. The owner starts one
   process, not two.

2. **Permission approvals.** The HUD gets an **approve/deny panel** for the
   SENSITIVE and CRITICAL tiers, and the **terminal remains the fallback**
   when the HUD is not attached. Voice is *not* an approval channel.

3. **Crew Folders.** `ui-ux-dev` owns `hud/` and `docs/hud/`. The Voice team
   (running as `backend-dev`) owns `casper/voice/`, `docs/voice/` and
   `tests/test_voice*.py`. The Team Lead owns
   `docs/voice-hud-integration-plan.md`. The reviewer owns
   `.claude/crew/review.md`.

**Why.** Decisions 1 and 2 answer ARCHITECTURE.md §12 open questions 2 (how
the UI is hosted) and 11 (whether a local HTTP API is exposed). Question 2
is now answered; question 11 is answered **for the HUD only** — the API is
local-only, loopback-bound, and exists to serve the owner's own HUD. It is
not a general-purpose integration surface for external tools, which remains
open.

**Rules out.** No separate Node server process at runtime. No Next.js server
runtime. No spoken approval path. No second source of truth in the HUD: the
HUD is a view over core state (ARCHITECTURE.md §3.16).

**Planning phase only.** Until the owner reviews the three plans, both teams
write planning documents only — no application code, and no changes to the
root Markdown files.

## 2026-12-15 — Milestone 8 Stage 4 (system tools)

**Decision.** Stage 4 ships exactly two tools — `process_list` and
`system_info` — following the file tools' pattern: a `ToolDefinition`, a
handler `(arguments, scope) -> str`, a `ToolError` subclass, and the scope
the executor resolves.

**Why.** `docs/milestone-8-plan.md` §11.0 narrowed Stage 4 to these two and
explicitly excluded volume and media control. Nothing wider was asked for.

**Rules out.** No shell tool, no application launcher, no volume or media
control.

## 2026-12-15 — `psutil` is the dependency for the system tools

**Decision.** The owner approved `psutil` (added to `pyproject.toml` as a
runtime dependency at `>=5.9`). `system_info` reads **memory** and **uptime**
through psutil; `process_list` reads the process table through psutil;
**disk stays on `shutil.disk_usage()`**. psutil is imported at module level,
so a missing declared dependency is a loud `ImportError` at startup rather
than a silent `unknown` in the output.

**Why.** The standard library has no memory API on Windows, and a
`/proc/meminfo` branch would be a second, divergent code path that the
Windows test suite could not exercise. psutil answers memory, uptime and the
process table in one cross-platform call. Disk is the exception:
`shutil.disk_usage()` already does it, cross-platform, with no dependency, so
psutil would add nothing there. The code stays within the psutil 5.9 API
surface so the declared floor is honest.

**Rules out.** No second dependency. No `try: import psutil / except
ImportError: return unknown` — a missing declared dependency must fail
loudly. No `/proc/meminfo` branch, no `ctypes` branch for uptime.

## 2026-12-15 — The process list is psutil, not `tasklist` / `ps`

**Decision.** The owner replaced the plan §12 line (`tasklist /FO CSV` on
Windows, `ps -eo pid,comm,pcpu,pmem` on Unix) with a single psutil path.
`casper/tools/process.py` no longer branches on `platform.system()`, no
longer spawns a subprocess, and no longer parses CSV or whitespace. The
table has the same four columns everywhere — **PID, Name, Memory (MB),
CPU%** — and is ordered by memory (RSS) descending. `ProcessListError`
remains, but it now wraps a failure of the *enumeration*, not of a
subprocess call.

**Why.** psutil gives real CPU share on Windows, where `tasklist` reports
none (the old code printed the literal `"N/A"`), and it reports memory as a
percentage of the machine, which is the measure the Unix branch used. One
code path also removes the branch the local Windows suite could not
exercise: the `ps` parsing was never run by the tests on this machine.

**Rules out.** The two-platform subprocess approach, and the plan's §12 line
that recorded it — `docs/milestone-8-plan.md` must be updated to match.
No subprocess is spawned by the tool, and `subprocess` is not imported. The
tool does not read command lines: a command line can carry a token or a
password, and the tool reports a process's identity, not its secrets.

## 2026-12-15 — A CPU reading of zero and a missing reading are not the same thing

**Decision.** `process_list` takes its CPU share from a **two-pass sample**:
the per-process counter is primed and discarded, the tool waits 0.5 seconds,
and the second read is the real delta. A process whose sample could not be
taken shows the literal `n/a` in the CPU column. The same rule applies to
the memory column. The listing states how many processes were found, how
many are shown, and — when the listing was cut at 50 — how many were not
shown.

**Why.** `psutil.Process.cpu_percent(interval=None)` returns the share since
the previous call on that same object, so the *first* call reads `0.0` — and
there `0.0` means "not measured yet", not "this process used no CPU".
Printing it as a reading would be a false number, which is exactly the
defect the whole stage is about. The cap is also not silent: a list that
looks complete but is not is worse than one that says it was cut.

**Rules out.** Reporting the first sample. Reporting a first-pass `0.0` as
a CPU share. Truncating the listing without saying so. The old comment that
claimed "the top 50 by memory" while sorting nothing.

## 2026-12-15 — An unreadable field says so, with the reason

**Decision.** `system_info` never reports `unknown` and never shows a
plausible-looking number for a field it could not read. A section that
fails collapses to one line naming the cause — `Memory: unavailable
({reason})` — and the other sections are still reported. One field's
failure never loses the rest of the snapshot, and `system_info` never raises
for a partial failure. The disk section names the volume it reports
(`Disk (C:\):`), because "the system disk" means different things on
different machines.

**Why.** The current code catches `Exception` and returns
`{"total": "unknown", ...}`. That is the shape that turned a missing
`Path` import — a `NameError` swallowed by a bare `except` — into disk
reporting `unknown` on every machine. A missing capability must not
masquerade as data, and a failure must not erase the readings that *did*
work.

**Rules out.** The bare `except Exception: return {...unknown...}` shape,
in any form. The word `unknown` as a placeholder. A field left blank. A
whole-tool failure for a single unreadable section.

The same rule applies to `process_list`, with one placeholder used for
every unreadable value: the literal **`n/a`**. The word `unknown` never
appears in either tool's output — it reads like a measured value, which is
what it is not.

## 2026-12-15 — The memory figures are derived, so they agree

**Decision.** `system_info` reports memory as `total`, `available`,
`used = total - available`, and
`percent = (total - available) / total`. The last two are **derived** from
the first two; psutil's own `used` and `percent` fields are not used as-is.

**Why.** psutil's `percent` is `(total - available) / total` on every
platform, but psutil's `used` is `active + wired` on macOS — which omits the
speculative pages — and so does not equal `total - available` there. On
Windows and Linux the two agree. Using psutil's raw fields would give the
owner a macOS snapshot whose "used" figure and "used %" figure describe
slightly different quantities. Deriving both from `total` and `available`
guarantees the three numbers agree everywhere.

**Rules out.** Reporting psutil's `mem.used` and `mem.percent` directly, on
any platform.

## 2026-12-15 — The tiers stay as the plan records them

**Decision.** `process_list` stays ROUTINE (auto-approved, **announced**)
and `system_info` stays SAFE (auto-approved, **silent**). The `system` scope
maps to `None` and the permission gate plus the agent allowlist are the
control — the scope map needs no change.

**Why.** `docs/milestone-8-plan.md` §13 records both tiers as owner
decisions, and they fit what the tools do: neither changes anything on the
machine. ROUTINE is right for `process_list` because the owner should see
that the machine was inspected; SAFE is right for `system_info` because it
is a passive snapshot of facts the owner could read off their own screen.
An unresolved scope is refused by the executor, so a misconfigured session
fails closed.

**Rules out.** Any prompting on either tool. Any new scope. Any argument
that would let either tool reach beyond reading.

## 2026-12-15 — The System agent's prompt distinguishes ROUTINE from SAFE

**Decision.** The `system` bundle's prompt names both tools, says both are
read-only and change nothing, and says that `process_list` runs without
asking but announces itself while `system_info` runs silently. It also says
the listing is the heaviest processes cut at 50 and that the output says so
when it is cut, and that an unreadable figure is stated as unavailable rather
than filled in. It claims neither file access nor the ability to change
anything, because the bundle holds neither.

**Why.** The current prompt says the tools "run without prompting", which
is true of `system_info` and half-true of `process_list` — ROUTINE runs
without asking but *announces*. The agent's own behaviour follows from this
prompt, so it has to be exact about what the owner sees.

**Rules out.** "Read-only tools that run without prompting" as a blanket
claim. Any prompt text that invites file operations or state changes. A
third `_PREVIOUS_BUNDLES` entry — the M7 `system.json` is already recorded
there, so the existing upgrade path covers it.
