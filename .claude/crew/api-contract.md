# Milestone 8, Stage 4 — API contract

*CASPER has no HTTP API. This file documents the **tool contract** for
Stage 4: what each tool is called, what the model is shown, what arguments it
accepts, how the permission gate treats it, what its handler returns, and
exactly how it fails. It also documents the two contracts Stage 4 changes
outside the tools themselves — the `system` agent bundle and the tool
registry.*

*The spec is [spec.md](spec.md). The decisions are in
[decisions.md](decisions.md).*

---

## 1. The tool contract, in general

Every tool in CASPER is a `ToolDefinition` (`casper/tools/definition.py`):

| Field | Meaning |
|---|---|
| `name` | What the model writes, and what the allowlist holds. |
| `description` | What the model is told the tool does. The **only** thing the model has to go on. |
| `parameters` | The JSON schema the arguments are checked against. |
| `tier` | The risk class the permission gate decides by (`PermissionTier`). |
| `scope` | The area the tool may touch. A scope mapped to `None` in the executor has no directory; the gate is the guard. |
| `handler` | `(arguments: dict, scope: Path | None) -> str`. The output text. |
| `target_detail` | `(arguments: dict, scope: Path | None) -> str`. Names the target for the approval prompt and the ROUTINE announcement. |

The rules that apply to both Stage 4 tools:

- The schema is validated at construction. A malformed schema is a loud
  failure.
- The handler is **synchronous**. `ToolExecutor.execute_async` runs it in a
  thread, so it does not block the event loop.
- A handler that raises returns a **recoverable** `ToolResult`; the executor
  never propagates the exception and the run continues.
- The output is truncated at `MAX_OUTPUT_CHARS` (20,000) by the executor,
  and the truncation is announced in the output.
- Every tool result is **fenced as untrusted data** by the orchestrator
  (`_as_tool_content`). A process name is attacker-chosen text, so this
  applies to the system tools as much as to a fetched web page.

### The `system` scope

`casper/cli.py` builds the executor scopes as:

```python
scopes = {
    "project": project_dir or Path.cwd(),
    "network": None,        # no filesystem scope; the gate is the control
    "system": None,         # read-only system queries; the gate is the control
}
```

The `system` scope is already wired and **is sufficient**. It maps to `None`,
so the handler receives `scope=None`; the executor refuses the tool outright
if the scope name is missing from the map, so a misconfigured session fails
closed rather than running a tool with a wider scope. The permission gate
plus the agent allowlist are the control: a tool an agent may not call never
reaches the gate, and the gate decides the tier.

**No change to the scope map is required for Stage 4.**

---

## 2. `process_list`

### 2.1 Identity

| Field | Value |
|---|---|
| Name | `process_list` |
| Module | `casper/tools/process.py` |
| Tier | `PermissionTier.ROUTINE` — auto-approved, **announced** |
| Scope | `system` (no directory) |
| Handler | `process_list(arguments: dict[str, Any], scope: Path | None) -> str` |
| `target_detail` | `process_list_target_detail(arguments, scope) -> str` → `"list: system processes"` |
| Arguments | None. |
| Side effects | None. It reads the process table and nothing else. |

### 2.2 The description the model sees

> "List the running processes with their PID, name, memory use and CPU share,
> heaviest first. Read-only; no arguments."

The description states the ordering, because the ordering is the tool's one
contractual promise beyond the data itself. It does not claim a CPU figure is
always available — the table says `n/a` where it is not.

### 2.3 The schema

```json
{
  "type": "object",
  "properties": {},
  "required": [],
  "additionalProperties": false
}
```

`{}` validates. Any key is refused with *"the argument 'x' is not accepted by
process_list"*.

### 2.4 The output

A fixed-width table with **exactly four columns, identical on every
platform**:

```
   218 processes found, showing the 50 largest by memory:

     PID  Name                             Memory (MB)    CPU%
    -------------------------------------------------------
      56  n/a                                 21.2      0.0
    8228  node.exe                            708.7      6.0
```

The rules the output obeys:

| Rule | Exact behaviour |
|---|---|
| Header line | `"{count} processes found, showing the {shown} largest by memory:"` — where `shown` is the number of rows actually printed. |
| Truncation notice | When `count > shown`, the header says `"showing the 50 largest by memory"`, and a trailing line says `"{hidden} more processes were not shown."` The count of what was hidden is stated, so the model cannot believe it saw everything. |
| No truncation | When `count <= 50`, no truncation line appears, and the header says `"showing all {count}"`. |
| Ordering | Descending by memory (RSS bytes). The rows are the largest first. |
| Memory column | `"{mb:.1f}"` — resident set size in megabytes (bytes / 1024 / 1024, one decimal). The header says `Memory (MB)`, so the unit is in the label. |
| CPU column | `"{cpu:.1f}"` where `cpu` is the sample, or the literal `n/a` when the sample could not be taken. A missing sample is **never** `0.0`. |
| Unknown name | The literal `n/a` when `Process.name()` is denied or the process died. Never an empty cell. |
| Unknown memory | The literal `n/a` in the memory column. Never `0`. |
| Process count | The count is the number of processes **successfully read**, not the number attempted. A process that died mid-listing is not in either count. |

**One placeholder, used for every unreadable value: the literal `n/a`.** The
word `unknown` never appears in the output of either system tool — it reads
like a measured value, which is exactly what it is not. (The exception is
the *reason* text in `system_info`'s failure lines, which names the actual
cause — that is a statement, not a placeholder.)

The header line is the announcement of a limit, in the same spirit as
`D27`'s "a limit that is hit is reported, not silently applied".

### 2.5 The CPU sample, and why it needs two passes

`psutil.Process.cpu_percent(interval=None)` returns the **CPU share of the
interval since the previous call on that same `Process` object**. The first
call on an object returns `0.0` — and `0.0` there means *"not measured yet"*,
not *"this process used no CPU"*. Presenting it as a real reading would be a
false number, which the house rules forbid.

The contract therefore specifies a **two-pass sample**:

1. Enumerate the processes once with `psutil.process_iter()`, keeping the
   `Process` objects.
2. Call `cpu_percent(interval=None)` on each, **discarding the result**. This
   primes the per-process counter. A process that cannot be primed is
   recorded as *not measurable*.
3. Sleep a short interval — **0.5 seconds**.
4. Read `cpu_percent(interval=None)` again. This is the real delta.
5. Sleep is bounded and the whole listing is bounded; the tool must not hang
   a run.

A process that was primed but whose second sample fails is reported as `n/a`.
A process that could not be primed at all is reported as `n/a` as well.

The measured value is a **short-window sample, not a lifetime average**. The
spec says so, and the tool's docstring must say so, because a process that
was busy a minute ago and is idle now legitimately reads `0.0`. A `0.0` from
the second pass is a real reading and is printed as `0.0`.

### 2.6 Skipped and failed processes

`psutil` fails per-process in ways the subprocess approach never had to
handle:

| Situation | Behaviour |
|---|---|
| `psutil.NoSuchProcess` — the process exited mid-listing | **Skip it.** It is not a failure of the tool. |
| `psutil.AccessDenied` — the OS refused the attribute | **Skip it**, and count it in the "skipped" figure. |
| `psutil.ZombieProcess` — the process is a zombie | **Skip it.** |
| `psutil.Error` (any other) | **Skip it**, and count it. |
| The enumeration itself raises (`psutil.Error` from `process_iter()`) | The handler raises `ProcessListError`. The executor turns it into a recoverable `ToolResult` and the run continues. |

The output states how many were skipped, when it is more than zero:
`"{skipped} processes could not be read and were skipped."`

### 2.7 What the tool does not read

- **No command line.** `cmdline` is never read. A command line can carry a
  token, a path or a password; the tool reports the process's identity, not
  its secrets.
- **No environment, no user, no open files, no network sockets.**
- **No subprocess.** The tool spawns nothing. `subprocess` is not imported.

### 2.8 No platform branch

There is one code path. `platform.system()` is not consulted. The table
columns, the ordering, the header and the units are the same on Windows,
Linux and macOS.

This is a change from the plan's §12 line, which recorded
`tasklist /FO CSV` on Windows and `ps -eo pid,comm,pcpu,pmem` on Unix. The
owner replaced that decision with psutil for both platforms. `plan §12` must
be updated to match, and `plan §2`'s module table row for `process.py` must
drop its "`ps`/`tasklist` wrapper" wording.

**The new §12 row text** (replacing "Windows vs Unix process listing"):

> Cross-platform process listing | 🟢 Decision made | `psutil.process_iter()` for
> every platform. One code path, four identical columns (PID, Name, Memory (MB),
> CPU%), ordered by memory descending. No subprocess, no command lines.

**The new §2 `process.py` row wording**: the module table row drops
"`ps`/`tasklist` wrapper" and says it lists running processes through `psutil`.

The Unix branch had a second property worth naming: the local test suite ran
on Windows and could not exercise the `ps` parsing at all. With one path,
the logic is exercised everywhere — but the tests still mock the psutil
boundary, so the suite never depends on the machine's real process table.

### 2.9 The psutil API surface used

Only APIs present in **psutil 5.9** are used, so the declared floor
(`psutil>=5.9`) is honest:

| API | Used for |
|---|---|
| `psutil.process_iter()` | The enumeration. |
| `psutil.Process.name()` | The name column. |
| `psutil.Process.cpu_percent(interval=None)` | The CPU column. |
| `psutil.Process.memory_info()` → `.rss` | The memory column. |
| `psutil.NoSuchProcess`, `psutil.AccessDenied`, `psutil.ZombieProcess` | The skip rules. |
| `psutil.Error` | The enumeration-failure rule. |

No psutil 6.x or 7.x-only API is used.

### 2.10 The module's public names

```python
__all__ = [
    "ProcessListError",
    "process_list",
    "process_list_tool",
    "process_list_target_detail",
]
```

`ProcessListError` is a `ToolError` subclass, as it is today.

---

## 3. `system_info`

### 3.1 Identity

| Field | Value |
|---|---|
| Name | `system_info` |
| Module | `casper/tools/system.py` |
| Tier | `PermissionTier.SAFE` — auto-approved, **not announced**, no prompt |
| Scope | `system` (no directory) |
| Handler | `system_info(arguments: dict[str, Any], scope: Path | None) -> str` |
| `target_detail` | **None.** A SAFE tool declares none, so the gate announces nothing beyond the tool name. |
| Arguments | None. |
| Side effects | None. |

### 3.2 The description the model sees

> "Show system information: the operating system, hostname, uptime, memory
> and disk. Read-only; no arguments."

### 3.3 The schema

```json
{
  "type": "object",
  "properties": {},
  "required": [],
  "additionalProperties": false
}
```

### 3.4 The output

```
OS: Windows 10 10.0.19045
Hostname: DESKTOP-AB18JBS
Architecture: AMD64
Python: 3.14.3
Uptime: 3h 9m

Memory:
  Total:     7.7 GB
  Used:      5.8 GB (74.9%)
  Available: 1.9 GB

Disk (C:\):
  Total: 237.9 GB
  Used:  218.7 GB (91.9%)
  Free:   19.3 GB
```

The exact structure, which the tests pin:

| Line | Source |
|---|---|
| `OS: {os_version}` | `_os_version()`. |
| `Hostname: {hostname}` | `socket.gethostname()`. |
| `Architecture: {machine}` | `platform.machine()`. |
| `Python: {version}` | `platform.python_version()`. |
| `Uptime: {uptime}` | `psutil.boot_time()`, formatted `d h m`. |
| blank line | |
| `Memory:` | |
| `  Total:     {total}` | `psutil.virtual_memory().total`. |
| `  Used:      {used} ({percent})` | `.used` and `.percent`. |
| `  Available: {available}` | `.available`. |
| blank line | |
| `Disk ({volume}):` | The volume the figures describe. |
| `  Total: {total}` | `shutil.disk_usage(volume).total`. |
| `  Used:  {used} ({percent})` | `.used` and the computed percentage. |
| `  Free:  {free}` | `.free`. |

The section label is `Disk ({volume}):`, **not** `Disk (system):`. The volume
is named, because "the system disk" is a phrase that means different things
on different machines and the owner may have several volumes.

### 3.5 The source of each figure — and why

| Figure | Source | Why |
|---|---|---|
| Memory | **`psutil.virtual_memory()`** | One call, cross-platform. The standard library has no memory API on Windows; a `/proc/meminfo` branch would be a second, divergent code path that the Windows suite could not exercise. psutil is the owner-approved dependency and it is exactly the case it is for. |
| Disk | **`shutil.disk_usage()`** | The standard library already does this, cross-platform, with no dependency. psutil's `disk_usage()` would add nothing. **Disk stays on `shutil`.** |
| Uptime | **`psutil.boot_time()`** | Cross-platform and exact. `GetTickCount64` via `ctypes` would be a second Windows-only path — and its default `ctypes` return type is a 32-bit signed int, which silently truncates the uptime after about 24.8 days. psutil avoids both problems. |
| OS version | `platform`, plus `/etc/os-release` on Linux | Unchanged from today. |
| Hostname | `socket.gethostname()` | Unchanged from today. |

### 3.6 The volume

`shutil.disk_usage()` needs a path that exists on the volume being measured.

| Platform | Volume |
|---|---|
| Windows | `Path.cwd().anchor` — `"C:\\"`, the root of the current drive. (`Path.cwd().drive + "\\"` is the same path, but `anchor` is already a root path and needs no string work.) |
| Unix | `"/"` |

`Path.cwd().anchor` is the fix for the open defect: the current code uses
`Path.cwd().drive` **without importing `Path`**, so it raises `NameError`, a
bare `except Exception` swallows it, and disk reports `unknown` on every
machine. The contract names `Path` explicitly: `from pathlib import Path` at
module level, or `os.path.abspath(os.sep)`.

Both spellings were verified against this machine: `Path.cwd().anchor` is
`'C:\\'` and `shutil.disk_usage(Path.cwd().anchor)` returns the drive's
figures.

### 3.7 Honesty — the rule that governs this tool

**A field that cannot be read must say so plainly, with the reason. It must
never say `unknown`, and it must never show a plausible-looking number.**

The current code's shape is forbidden:

```python
except Exception:
    return {"total": "unknown", "used": "unknown", ...}
```

That shape is what turns a missing capability — a `NameError`, a missing
dependency, a permission error — into a plausible-looking "unknown" that the
model then reports to the owner as fact. The three rules that replace it:

1. **One field's failure does not lose the rest.** A memory failure still
   leaves the OS, hostname, architecture, uptime and disk in the output.
   `system_info` never raises for a partial failure.
2. **The failure is stated, with its cause.** The line reads
   `Memory: unavailable ({reason})` — the reason being the exception's
   message. Not `unknown`, not a blank, not a zero.
3. **The exception is not swallowed silently.** Each source is read in its
   own `try`, and only the *specific* exceptions that source can raise are
   caught. A catch-all `except Exception` that returns a placeholder is
   forbidden; a catch-all that is logged and turned into a stated failure is
   acceptable, but the narrow catch is preferred.

The exact failure lines:

| Section fails | The line |
|---|---|
| Memory | `Memory: unavailable ({reason})` — the whole section collapses to one line. |
| Disk | `Disk ({volume}): unavailable ({reason})` — the volume is still named, so the owner knows *what* could not be read. |
| Uptime | `Uptime: unavailable ({reason})` |
| OS version | `OS: {fallback}` — the fallback is a real description, never empty and never `unknown` (see §3.8). |

A section that fails must **not** also leave its individual lines behind
(`Total: …`, `Used: …`) — that would look like data.

### 3.8 The OS line

| Platform | The line |
|---|---|
| Windows | `Windows {platform.release()} {platform.version()}` |
| macOS | `macOS {platform.mac_ver()[0]}` |
| Linux | The `PRETTY_NAME=` value from `/etc/os-release`, unquoted. If the file is missing or has no `PRETTY_NAME`, the fallback is `Linux {platform.release()}`. |
| Other | `platform.system()` |

The Linux fallback is a real description of the machine, not a placeholder.

**The file is read through the file object's `readlines()`.** The existing
test `tests/test_system_tools.py::TestSystemInfoExecution::test_linux_os_version`
mocks a file object that defines `readlines()` and **not** `__iter__`, so an
implementation that iterates the file object directly raises `TypeError` and
the test fails. The implementation must either call `readlines()` or iterate
lines explicitly — the contract requires `readlines()`, so the existing test
passes **unchanged**.

### 3.9 The memory figures must agree

The three figures come from one `psutil.virtual_memory()` call, so they are
consistent by construction. The test pins the relation anyway, because a
future edit that recomputes `used` from a different source would otherwise
produce a snapshot whose parts disagree:

```
used == total - available
percent == (total - available) / total
```

`psutil`'s own fields do not satisfy this everywhere, which is why the
contract specifies **derived** figures rather than psutil's raw ones:

| Platform | psutil's `used` | `total - available` | Agree? |
|---|---|---|---|
| Windows | `total - availphys` | `total - availphys` | Yes. |
| Linux | `total - avail` | `total - avail` | Yes. |
| macOS | `active + wired` | `active + wired + speculative` | **No** — psutil's `used` omits the speculative pages. |

psutil's own `percent` is `(total - available) / total` on all three
platforms. So on macOS, psutil's `used` and psutil's `percent` describe
slightly different quantities.

The contract therefore specifies:

- `total` — `mem.total`
- `available` — `mem.available`
- `used` — **`mem.total - mem.available`** (derived)
- `percent` — **`(total - available) / total * 100`**, one decimal
  (derived; this matches psutil's own `percent` on every platform)

and does **not** use `mem.used` or `mem.percent`. The reason is not that
psutil's numbers are wrong — they are psutil's definitions — but that the
three numbers the owner reads must describe the same quantity on every
machine. Deriving both from `total` and `available` guarantees that.

### 3.10 The formatting helpers

Both helpers stay as they are today, and their tests stay as they are:

| Helper | Contract | Test |
|---|---|---|
| `_format_bytes(value: int) -> str` | `"512.0 B"`, `"1.5 KB"`, `"10.0 MB"`, `"5.0 GB"`. 1024-based. | `TestFormatBytes` — unchanged. |
| `_format_uptime(seconds: int) -> str` | `"1d 1h 1m"`, `"1h 1m"`, `"2m"`, `"30s"`. Leading zero-valued units are dropped. | `TestFormatUptime` — unchanged. |

`_format_bytes` extends to `TB`, then `PB`.

### 3.11 The psutil API surface used

`psutil.virtual_memory()`, `psutil.boot_time()`. Both exist in psutil 5.9.

### 3.12 The module's public names

```python
__all__ = [
    "SystemInfoError",
    "system_info",
    "system_info_tool",
    "_format_uptime",
    "_format_bytes",
]
```

`SystemInfoError` is a `ToolError` subclass, as it is today. It is raised
only for a failure the tool cannot express in its output; a partial failure
is expressed in the output, not raised.

---

## 4. The dependency contract

`pyproject.toml` gains one runtime dependency — **already added by the Team
Lead**, and not the architect's change:

```toml
dependencies = [
    "keyring>=25",
    "openai>=3",
    # The system tools read the machine's memory and process usage (Milestone 8, Stage 4).
    "psutil>=5.9",
]
```

Rules:

- **`psutil` is imported at module level** in `casper/tools/system.py` and
  `casper/tools/process.py`. A declared dependency that is missing is a
  loud `ImportError` at startup — not a silent `unknown` in the output.
  The current `try: import psutil / except ImportError: return unknown`
  shape is **forbidden** for the same reason the bare `except Exception`
  shape is.
- **No other dependency is added.** Disk stays on `shutil`, uptime on
  psutil, the OS line on `platform`.
- The code stays within the **psutil 5.9** API surface, so the floor is
  honest. See §2.9 and §3.11.

---

## 5. The bundle contract

### 5.1 The `system` agent

`casper/agents/bundles.py`, the `system.json` entry:

| Field | Value |
|---|---|
| `name` | `system` |
| `description` | `desktop and system operations` (unchanged) |
| `tools` | `["process_list", "system_info"]` |
| `memory_scope` | `none` (unchanged) |
| `keywords` | `["desktop", "system", "machine", "process", "install"]` (unchanged) |
| `is_default` | `false` (unchanged) |

### 5.2 The prompt

The current prompt says the tools "run without prompting", which is true of
`system_info` (SAFE, silent) and **half-true of `process_list`** (ROUTINE
runs without asking but *announces* itself). The prompt must distinguish
them, because the agent's own behaviour follows from it.

The prompt must also not claim more than the bundle holds. The bundle has no
file tool and no write tool, so the prompt must not invite file operations.

The required content:

| The prompt must | Because |
|---|---|
| Name both tools and say what each reports. | The model has to know which tool answers which question. |
| Say both are read-only and neither changes anything on the machine. | It is the reason the tiers are as low as they are. |
| Say `process_list` runs without asking but announces itself, and `system_info` runs silently. | The ROUTINE/SAFE distinction. |
| Say the listing is the heaviest processes, cut at 50, and that the output says so when it is cut. | The model must not promise the owner a complete list. |
| Say a figure that could not be read is stated as unavailable rather than filled in. | The model must not present a placeholder as a number. |
| Keep the existing untrusted-data paragraph. | A process name is attacker-chosen text. |
| Not claim file access or the ability to change anything. | The bundle holds neither. |

### 5.3 The upgrade path

`casper/agents/bundles.py` holds `_PREVIOUS_BUNDLES`, the bundles CASPER
last shipped, so an installation that ran before a tool arrived gains it
without the owner's file being overwritten.

**Stage 4 needs no new entry.** The M7 `system.json` (no tools, "the system
tools arrive in the next milestone") is already in `_PREVIOUS_BUNDLES`, and
`_is_unchanged_previous` compares the file on disk against it. A `system.json`
that is byte-for-byte the M7 bundle is rewritten to the Stage 4 bundle; a
`system.json` the owner has edited in any way is left alone.

The test `test_an_unchanged_bundle_is_brought_up_to_date` covers the
mechanism for `developer.json`; Stage 4 adds the same case for `system.json`.

---

## 6. The registry contract

### 6.1 The tools `_build_tools` registers

`casper/cli.py::_build_tools(config, tracker)` — the exact order, which is
the order `registry.names()` returns:

| # | Tool | Registered when |
|---|---|---|
| 1 | `read_file` | Always. |
| 2 | `list_files` | Always. |
| 3 | `write_file` | Always. |
| 4 | `process_list` | Always. |
| 5 | `system_info` | Always. |
| 6 | `web_search` | Only when a search provider is configured and usable. |
| 7 | `web_fetch` | Always. |

So:

```python
# No search provider configured:
("read_file", "list_files", "write_file",
 "process_list", "system_info", "web_fetch")

# A search provider is configured:
("read_file", "list_files", "write_file",
 "process_list", "system_info", "web_search", "web_fetch")
```

`web_search` sits between `system_info` and `web_fetch` because it is the
conditional one — it is registered after the unconditional tools and before
the remaining unconditional one. This keeps the order stable whichever way
the search backend is configured.

`registry.names()` is the tuple of the registry's insertion order, so the
order above is what `tests/test_cli_agents.py` asserts.

### 6.2 What does not change

- The executor's scope map. `"system": None` is already there and is
  sufficient (§1).
- The `ToolRegistry` itself.
- The `web_search` registration rule: no backend configured means no
  `web_search` tool.

---

## 7. The base system prompt contract

`casper/conversation/prompt.py::SYSTEM_PROMPT` — the standing prompt every
conversation opens with. Its closing paragraph names what CASPER can and
cannot do, and it is currently **false** in two ways:

> "You have no voice, no web access, no shell, no desktop control, and no
> ability to change anything on the machine."

- **"no web access"** — false since Stage 1. `web_search` and `web_fetch`
  exist.
- **"no ability to change anything on the machine"** — false since Stage 3.
  `write_file` writes, and `list_files` and the system tools read.

A stale prompt is a false claim to the model (ARCHITECTURE.md §3.4a), so
Stage 4 fixes it.

The corrected paragraph must:

| Must | Must not |
|---|---|
| Say CASPER can search the web and fetch pages. | Say the search is unrestricted — `web_search` and `web_fetch` are SENSITIVE-tier and the owner approves each one. |
| Say an agent can read, list and write files inside the project directory. | Say a write is unrestricted — `write_file` is CRITICAL-tier and the owner approves every write. |
| Say an agent can list running processes and read system status. | Say the system agent can change anything — neither system tool writes or ends anything. |
| Keep the "no voice, no shell, no desktop control" claim, which is still true. | Drop the honest limits. |
| Keep the untrusted-data paragraph. | — |

The prompt must not enumerate the tools exhaustively — it states
*capabilities*, and the model is shown the tool schemas separately. It must
be true.

**A test pins one of the false claims.**
`tests/test_conversation.py::TestSystemPrompt::test_the_prompt_does_not_claim_unimplemented_capabilities`
currently asserts `"no web access" in SYSTEM_PROMPT`. That assertion is
**false against the corrected prompt** and must change with it. The test
keeps asserting `"no voice"` and `"no shell"` — both still true — and gains
assertions that the prompt does not deny what CASPER can now do.

`README.md` carries the same defect ("no voice, no web access, no shell and
no desktop control — and its system prompt tells the model so"). It changes
with the prompt.

---

## 8. The documentation contract

| File | What changes |
|---|---|
| `ROADMAP.md` | Task 6.5 (system tools) records Stage 4 as implemented; the Phase 6 status line records the system slice. **Phase status lives only here.** Task 6.8 (developer tools) is not touched by this stage. |
| `ARCHITECTURE.md` | §3.13's module table gains `process.py` and `system.py`; a new "Implementation (Phase 6, Milestone 8, Stage 4)" subsection records the rules in §2 and §3 above; §3.15's status paragraph records Stage 4. §3.6's System-agent row in the agent table gains its two tools. |
| `README.md` | The tools table lists `process_list` and `system_info` with their tiers and scopes; the agents table shows the System agent's two tools; a short section explains what the system tools report and what they will not do. The "What the session is not" paragraph (line ~240) drops the false "no web access" claim — CASPER fetched the web in Stage 1. |
| `CASPER.md` | §12's "what exists now" paragraph says seven tools ship; the System agent is described as holding two; the system tools are removed from the "what does not exist yet" list. The "Five tools ship" sentence becomes "Seven tools ship", and the four-and-fifth paragraph is joined by a sixth-and-seventh. |
| `docs/milestone-8-plan.md` | The Status block says Stage 4 is implemented; §11's Stage 4 row is marked; **§12's "Windows vs Unix process listing" row is replaced** with the psutil decision; §2's `process.py` row drops its "`ps`/`tasklist` wrapper" wording; the "Remaining action" line and the closing line move on to Stage 5 / the consolidated review. |

---

## 9. The test contract

| File | What it covers |
|---|---|
| `tests/test_system_tools.py` | Rewritten. Covers criteria 1–29 and 48. Every psutil boundary is mocked (`psutil.virtual_memory`, `psutil.boot_time`, `psutil.process_iter`) — no test depends on the machine's real process table, and none hits the network. |
| `tests/test_agents.py` | Criterion 38 replaces `test_the_system_agent_has_no_tools_yet`. |
| `tests/test_cli_agents.py` | Criteria 39 and 40 replace the two stale assertions. |
| `tests/test_conversation.py` | Criterion 35a replaces the assertion that pins `"no web access"` in `SYSTEM_PROMPT`. |
| `tests/test_tools_extended.py` | Unchanged — the file-tool tests must keep passing. |

The suite runs with:

```
cd /c/projects/casper && ./.venv/Scripts/python.exe -m pytest -q
```

No test may hit the network, and no test may require a credential.
