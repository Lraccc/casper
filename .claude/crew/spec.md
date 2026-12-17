# Milestone 8, Stage 4 — System Tools

*Spec written by the architect. The companion contract is
[api-contract.md](api-contract.md); the decisions are in
[decisions.md](decisions.md).*

---

## 1. Goal

Give CASPER two read-only tools that answer questions about the machine it is
running on, and wire them into the System agent:

- **`process_list`** — what is running: PID, name, memory and CPU share.
- **`system_info`** — what the machine is: OS, hostname, uptime, memory, disk.

Both are **observational**. Neither changes anything on the machine. That is
the whole of Stage 4, and the reason both tiers are low: `process_list` is
ROUTINE (auto-approved, announced), `system_info` is SAFE (auto-approved,
silent) — as `docs/milestone-8-plan.md` §13 records.

The stage also has to leave the codebase honest. Three things in the working
tree are false as they stand, and "fixing" them is part of the stage, not a
follow-up:

1. `system_info` reports disk as `unknown` on every machine, because
   `_disk_info()` uses `Path` without importing it and a bare
   `except Exception` swallows the resulting `NameError`.
2. The process listing claims to be "the top 50 by memory" while sorting
   nothing — on Windows `tasklist` is not sorted by memory at all.
3. CASPER's base system prompt tells the model it has "no web access" and "no
   ability to change anything on the machine". Both became false in Milestone 8
   (Stages 1–3), and the system tools widen the gap further.

## 2. Scope

### In

| Item | Notes |
|---|---|
| `casper/tools/process.py` — `process_list` | Rewritten on `psutil` (owner decision). ROUTINE tier, `system` scope. |
| `casper/tools/system.py` — `system_info` | Memory from `psutil`, disk from `shutil.disk_usage`. SAFE tier, `system` scope. |
| The `system` agent bundle | Tools `["process_list", "system_info"]`, and a prompt that describes what the tools do and what they cannot do. |
| The `system` scope in `casper/cli.py` | Already present (`"system": None`). Confirmed as sufficient. |
| The registry wiring in `casper/cli.py::_build_tools` | Order pinned in the contract. |
| The base system prompt | Its stale capability claims are corrected. |
| The documentation set | `ARCHITECTURE.md`, `README.md`, `CASPER.md`, `ROADMAP.md`, `docs/milestone-8-plan.md`. |
| The tests | `tests/test_system_tools.py` rewritten; the three stale Stage-3-era assertions updated. |

### Out

- **Volume and media control.** `docs/milestone-8-plan.md` §11.0 excludes
  them; they were never in Stage 4's scope.
- **A shell tool, an application launcher, a window-control tool.** Stage 6
  territory, and the desktop tools are a separate decision.
- **A kill / terminate / priority tool.** Nothing in Stage 4 may change the
  machine's state.
- **A second dependency.** `psutil` is the only addition, and the owner has
  approved it. Disk stays on the standard library.

## 3. User stories

1. **As the owner,** I want to ask "what is running on this machine?" and get
   an answer without being interrupted by a permission prompt — but I want to
   *see* that it looked, so I know it happened.
2. **As the owner,** I want to ask "how much memory and disk have I got left?"
   and get real numbers, not `unknown`.
3. **As the owner,** I want the numbers to be the same on every machine, so a
   report I read on Windows means the same thing as one I read on Linux.
4. **As the owner,** I want to know when a tool *could not* read something, so
   I do not mistake a missing reading for a real one.
5. **As the owner,** I want to know when the listing was cut short, so I do not
   believe I have seen every process.
6. **As the owner,** I want CASPER's own description of its capabilities to be
   true, so it does not tell me it cannot do something it can, or promise
   something it cannot.
7. **As the owner,** I want the process list to reveal process *names* and
   nothing more — not the command lines, which can carry my secrets.

## 4. Acceptance criteria

Every criterion below is checkable by a test. "Test" means a test in
`tests/`; the file each group belongs in is named where it is not obvious.

### 4.1 `process_list`

| # | Criterion |
|---|---|
| 1 | `process_list` is registered, is `PermissionTier.ROUTINE`, and declares scope `system`. |
| 2 | Its schema accepts no arguments, and rejects any argument the model supplies. |
| 3 | The gate auto-approves it without asking, and the announcement names the target: `list: system processes`. |
| 4 | The audit log records the decision as `AUTO` / `ROUTINE`. |
| 5 | The output is a table with exactly the columns **PID**, **Name**, **Memory (MB)**, **CPU%** — the same four columns on every platform. |
| 6 | The output states how many processes were found and how many are shown. |
| 7 | The processes shown are the largest by memory (RSS), in descending order. (Test with a mocked psutil boundary.) |
| 8 | When more processes were read than the cap of 50, the output says how many were not shown. |
| 9 | A process whose CPU share could not be measured shows `n/a` in the CPU column — never `0.0`. |
| 10 | A process whose memory could not be read shows `n/a` in the memory column — never `0`. |
| 11 | A process that exits or is denied mid-listing is skipped, the tool still succeeds, and the output says how many were skipped. |
| 12 | If the enumeration itself fails, the tool raises a recoverable error and the executor turns it into a recoverable `ToolResult`; the run continues. |
| 13 | The output contains no command line. (Test: a mocked process whose command line holds a secret must not have it in the output.) |
| 14 | The tool spawns no subprocess. (Test: patch `subprocess.run` and assert it was not called.) |
| 15 | There is no platform branch: patching `platform.system()` to return `Linux` produces the same four columns. |

### 4.2 `system_info`

| # | Criterion |
|---|---|
| 16 | `system_info` is registered, is `PermissionTier.SAFE`, and declares scope `system`. |
| 17 | Its schema accepts no arguments, and rejects any argument the model supplies. |
| 18 | The gate auto-approves it without asking, and the tool declares no `target_detail` — so no target is announced. |
| 19 | The audit log records the decision as `AUTO` / `SAFE`. |
| 20 | The output carries, in this order: the OS line, the hostname, the architecture, the Python version, the uptime, a `Memory:` section and a `Disk:` section. |
| 21 | Memory comes from `psutil.virtual_memory()` and reports total, used, available and a percentage. |
| 22 | The three memory figures agree with each other: `used == total - available`, and the percentage equals `(total - available) / total`. Both are derived, not psutil's raw `used`/`percent` fields — psutil's `used` omits the speculative pages on macOS, so its `used` and its `percent` describe slightly different quantities there. |
| 23 | Disk comes from `shutil.disk_usage()`, and the section label names the volume it reports (the drive anchor on Windows, `/` on Unix) — not a vague "system". |
| 24 | A section whose source fails says plainly that it is unavailable, and names the reason. It never says `unknown`, and never shows a plausible-looking number. (Test: mock the source to raise and assert the reason appears.) |
| 24a | Neither tool's output ever contains the word `unknown`. The single placeholder for an unreadable value is the literal `n/a`. |
| 25 | One unreadable section does not lose the rest of the snapshot: `system_info` never raises for a partial failure. |
| 26 | Uptime comes from `psutil.boot_time()` and is formatted as `d h m`. (Test: mock `boot_time` and assert the formatted value.) |
| 27 | On Linux the OS line is the `PRETTY_NAME` from `/etc/os-release`; when that file cannot be read, the OS line is `Linux <release>` — never empty, never `unknown`. |
| 28 | The existing `tests/test_system_tools.py::TestSystemInfoExecution::test_linux_os_version` passes **unchanged**: the implementation reads the file through the file object's `readlines()`. |
| 29 | The tool result is fenced as untrusted data by the orchestrator, like every other tool result — a process name is attacker-chosen text. (Test: a process named with a fence marker comes back neutralised.) |

### 4.3 Wiring, bundle and registry

| # | Criterion |
|---|---|
| 30 | `_build_tools` registers exactly `("read_file", "list_files", "write_file", "process_list", "system_info", "web_fetch")` with no search provider configured, and `("read_file", "list_files", "write_file", "process_list", "system_info", "web_search", "web_fetch")` with one. |
| 31 | The `system` bundle's tools are exactly `("process_list", "system_info")`, and its memory scope stays `none`. |
| 32 | The `system` bundle's prompt states that both tools are read-only, and distinguishes them: `process_list` runs without asking but announces itself, `system_info` runs silently. |
| 33 | The `system` bundle's prompt claims neither file access nor the ability to change anything — the bundle holds no file tool and no write tool. |
| 34 | An installation whose `system.json` is byte-for-byte the M7 bundle is brought up to date; an edited `system.json` is left alone. (The existing `_PREVIOUS_BUNDLES` mechanism covers this — no third entry is needed.) |
| 35 | The base system prompt no longer claims "no web access" or "no ability to change anything on the machine", and it names the capabilities CASPER actually has. |
| 35a | `tests/test_conversation.py::TestSystemPrompt::test_the_prompt_does_not_claim_unimplemented_capabilities` is updated: it still asserts "no voice" and "no shell" (both true), and no longer asserts "no web access" (false since Stage 1). A new assertion pins that the prompt does **not** deny the capabilities CASPER has. |
| 35b | The prompt does not use 3.13+-only syntax, and the code runs on Python 3.12 (`pyproject.toml` says `requires-python = ">=3.12"`; the venv happens to be 3.14.3). |
| 36 | `psutil>=5.9` is a runtime dependency and is imported at module level: a missing declared dependency is a loud failure, not a silent `unknown`. |
| 37 | The implementation uses only APIs present in psutil 5.9: `virtual_memory`, `boot_time`, `process_iter`, `Process.name`, `Process.cpu_percent`, `Process.memory_info`, `psutil.Error`, `psutil.NoSuchProcess`, `psutil.AccessDenied`, `psutil.ZombieProcess`. (Test: the installed `psutil.__version__` satisfies the declared floor.) |

### 4.4 The stale assertions

| # | Criterion |
|---|---|
| 38 | `tests/test_agents.py::TestTheBuiltInBundles::test_the_system_agent_has_no_tools_yet` is replaced by a test asserting the system agent's tools are `("process_list", "system_info")`. |
| 39 | `tests/test_cli_agents.py::TestTheAgentsCommand::test_an_agent_with_no_tools_says_so` is replaced by a test asserting every built-in agent has at least one tool, **and** a test that registers a hand-written agent with an empty allowlist and asserts the `(none yet)` fallback still appears — so the branch stays covered. |
| 40 | `tests/test_cli_agents.py::TestBuildingTheRegistries::test_the_tools_are_registered` asserts the exact tuple from criterion 30. |

### 4.5 The documentation

| # | Criterion |
|---|---|
| 41 | `ROADMAP.md` task 6.5 and the Phase 6 status line record Stage 4. Phase status lives **only** in `ROADMAP.md`. |
| 42 | `ARCHITECTURE.md` §3.13's tool table lists `process.py` and `system.py`, and a Stage 4 implementation subsection records the rules. §3.15's status paragraph records Stage 4. |
| 43 | `README.md`'s agents and tools tables list the two new tools and the System agent's allowlist. |
| 44 | `CASPER.md` §12's "what exists now" paragraph says seven tools ship and that the System agent holds two, and no longer lists the system tools among the things that do not exist. |
| 45 | `docs/milestone-8-plan.md`'s Status block, the §11 Stage 4 row, the §12 process-listing row, the "Remaining action" line and the closing line all reflect Stage 4. |

### 4.6 The suite

| # | Criterion |
|---|---|
| 46 | The complete suite passes: `./.venv/Scripts/python.exe -m pytest -q` with no failures and no errors. |
| 47 | No test hits the network, and no test depends on the machine's real process table: every psutil boundary is mocked. |
| 48 | The tests mock the psutil boundary rather than the platform, so the same assertions hold on Windows and on Linux. |

## 5. What the stage does not claim

- The process listing is a **snapshot**, not a monitor. It is not sorted by
  anything except memory, and it is not a ranking of "the heaviest
  processes" — it is the heaviest processes, cut at 50.
- The CPU share is a **short-window sample**, not a lifetime average. A
  process that was busy a minute ago and idle now reads `0.0`.
- The disk figure is the volume CASPER is **running on**, not every volume on
  the machine.
- Nothing here can end a process, change a priority, or write to disk.
