# Milestone 8, Stage 4 — coordination plan

*(Team Lead's file. The contract is `api-contract.md`; the spec is `spec.md`;
the decisions are `decisions.md`.)*

## Where the stage stands

| Step | State |
|------|-------|
| Owner approval for Stage 4 | Given |
| `psutil` installed and declared (`psutil>=5.9`) | Done — psutil 7.2.2 in the venv, verified working |
| Owner decision: psutil for the process list too | Given — replaces the plan §12 `tasklist`/`ps` line |
| Architect: spec + contract + decisions | Done — 48 acceptance criteria |
| backend-dev: implementation + docs | In progress |
| qa-tester: test suite | In progress (parallel — disjoint folders) |
| reviewer: independent review of Stages 3 + 4 | After both land |
| Closeout report | After the review |

## The owner decisions that shape this stage

1. **psutil for memory, uptime and the process table.** Disk stays on
   `shutil.disk_usage()` — the standard library already does it, so psutil
   would add nothing there.
2. **One cross-platform process path.** No `platform.system()` branch, no
   subprocess, no CSV or `ps` parsing. Four identical columns everywhere.
3. **The base system prompt's stale capability claims are in scope.** They
   became false in Stages 1–3; the system tools widen the gap.

## The three defects this stage exists to close

1. `system_info` reported disk as `unknown` on every machine — `Path` used
   without an import, `NameError` swallowed by a bare `except Exception`.
2. `process_list` claimed "the top 50 by memory" while sorting nothing —
   `tasklist` is not sorted by memory.
3. The base system prompt claimed "no web access" and "no ability to change
   anything on the machine", both false since Stages 1–3.

All three are the same failure mode: **a swallowed exception turning a
missing capability into a plausible-looking false value.** The contract
forbids that shape in any form — `unknown` never appears in either tool's
output; the only placeholder is the literal `n/a`.

## The trap the contract exists to catch

`psutil.Process.cpu_percent(interval=None)` returns the share since the
previous call on that *same* object, so the first call reads `0.0` — and
there `0.0` means "not measured yet", not "this process used no CPU".

Verified on this machine: a naive first read gives **0.0 for all 218
processes**. The contract therefore specifies a two-pass sample (prime and
discard, wait 0.5 s, read for real). A sample that cannot be taken is `n/a`,
never `0.0`.

## The folder split, and why it is safe

backend-dev owns `casper/` (except `casper/voice/`) and the four root
Markdown files; qa-tester owns `tests/`. They never touch the same file, so
they ran in parallel without collision.

Two other teams (Voice on `casper/voice/`, HUD on `hud/`) are running in
their own worktrees in parallel. backend-dev was told explicitly to stay out
of both.

## Verification before the closeout

- The full suite passes, with no failures.
- Both tools run **for real** on the owner's machine and show real numbers —
  no `unknown`, real CPU (not all 0.0), real memory in MB.
- The independent reviewer checks the stage against the contract.
- `docs/milestone-8-plan.md` is consistent with the code that ships.

## What the stage does not claim

- The listing is a **snapshot**, not a monitor.
- The CPU share is a **short-window sample**, not a lifetime average.
- The disk figure is the volume CASPER is **running on**, not every volume.
- Nothing here can end a process, change a priority, or write to disk.
