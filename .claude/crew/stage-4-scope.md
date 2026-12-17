# Stage 4 — verified scope for the builder

*(Team Lead's working notes. Not part of the contract — the contract is
`api-contract.md`. Everything here was checked against the code and by running
the tools on this machine.)*

## Verified defects (all reproduced, not inferred)

1. **`casper/tools/system.py` — `Path` is used but never imported.**
   `_disk_info()` calls `Path.cwd().drive` (line ~111) with no `from pathlib
   import Path`. The `NameError` is swallowed by the bare `except Exception`,
   so disk info **silently reports "unknown"** on every call. Confirmed:
   `_disk_info()` returns all-unknown on this machine.

2. **`casper/tools/system.py` — `psutil` is not a dependency.**
   `_memory_info()` imports `psutil`, which is neither in `pyproject.toml`
   nor installed. The `ImportError` is swallowed the same way, so memory info
   **silently reports "unknown"**. Confirmed: `import psutil` → ModuleNotFoundError.

   Both #1 and #2 are the same failure mode: a swallowed exception turning a
   missing capability into a plausible-looking but false output. A field that
   cannot be read must say so plainly, not show "unknown" as if it were a value.

3. **`tests/test_system_tools.py::TestSystemInfoExecution::test_linux_os_version`**
   — the mock file object defines `readlines()` but `_os_version()` iterates
   the file object directly (`for line in f`). The mock is wrong; decide
   whether the code or the mock should change and make them agree.

4. **Three stale Stage-3-era assertions:**
   - `tests/test_agents.py::TestTheBuiltInBundles::test_the_system_agent_has_no_tools_yet`
     — asserts `system.tools == ()`. The system agent now has two tools.
   - `tests/test_cli_agents.py::TestTheAgentsCommand::test_an_agent_with_no_tools_says_so`
     — asserts `"(none yet)"` appears in `/agents`. **No agent has no tools any
     more.** The assertion needs a different subject, or the behaviour needs a
     different subject.
   - `tests/test_cli_agents.py::TestBuildingTheRegistries::test_the_tools_are_registered`
     — expects exactly `("read_file", "list_files", "write_file", "web_fetch")`.
     The registry now also holds `process_list` and `system_info`.

## Honest-output defects (the kind the reviewer will find)

5. **`process_list` claims a sort it does not perform.**
   The comment says "top 50 by memory" but the implementation truncates to the
   *first* 50 rows, and `tasklist` is not sorted by memory. Either sort
   honestly or stop claiming it. The truncation must also be **announced to
   the model** — silently returning 50 of 300 processes invites the model to
   report it saw them all.

6. **The `system` bundle prompt says the tools "run without prompting."**
   `process_list` is ROUTINE: it auto-approves but **announces**. `system_info`
   is SAFE: fully auto, no announcement. The prompt should distinguish the two.

7. **The base system prompt makes false claims.**
   `casper/conversation/prompt.py` says "You have no voice, no web access, no
   shell, no desktop control, and no ability to change anything on the
   machine." Since Stages 1–3 that is false: CASPER **can** search the web,
   fetch pages, and write files. The file's own docstring says "the closing
   paragraph must change with it: the prompt tells the model what it can and
   cannot do, so a stale paragraph becomes a false claim."
   `tests/test_conversation.py::test_the_prompt_does_not_claim_unimplemented_capabilities`
   currently pins the string `"no web access"` — **that test must change with
   the prompt.** "No voice" and "no shell" remain true; keep them.
   `README.md` has the same defect ("no voice, no web access, no shell and no
   desktop control — and its system prompt tells the model so").

## Documentation surfaces that must change (backend-dev owns these)

| File | What is stale |
|------|---------------|
| `ROADMAP.md` | Phase 3 status line (~line 39): "Outstanding: the second batch of tools, which is Milestone 8"; Phase 6 status line (~line 634): "The system and desktop tool sets ... are outstanding"; task **6.5**: says the process and system-status tools are outstanding (Milestone 8, Stage 4); task **3.7**: "Research and System are declared and selectable but hold no tools yet" — both now have tools. Phase status lives **only** here. |
| `ARCHITECTURE.md` | The `casper.tools` module table (line ~522) lists `files.py`, `search.py`, `web.py` — no `process.py` or `system.py`. Needs a Stage 4 implementation subsection next to the Stage 3 one, and the tool table. |
| `README.md` | `/agents` sample output shows `system` with `tools: (none yet)` (line ~259) and `/tools` output omits the two new tools (lines ~262-266); the "What the session is not" paragraph (line ~240); the `casper/` tree (line ~115) omits `process.py`/`system.py`; the status paragraph at the top (line ~12) still says "there is no voice and no automation yet". |
| `CASPER.md` | The "what exists now" paragraph (line ~255) names what does not exist yet — needs the system tools added. |
| `docs/milestone-8-plan.md` | The Status block at the top (Stages 1–3 implemented → Stage 4), the Stage 4 row in §11, the "Remaining action" line and the closing line in §16, and the §2 file table (which already lists `process.py`/`system.py` — verify it matches what is actually built). Also §11.0's table says Stage 4 "✅ Owner, before Stage 4 begins" — the owner has now approved. |

## What is already done and must NOT be re-done

- The `system` scope is already wired in `casper/cli.py` (`scopes={... "system": None}`).
- `_build_tools` already registers `process_list_tool()` and `system_info_tool()`.
- `casper/tools/__init__.py` already exports both.
- The `system` bundle already lists `["process_list", "system_info"]`.
- `casper/tools/process.py` implements the Windows `tasklist /FO CSV /NH` and
  Unix `ps -eo pid,comm,pcpu,pmem` paths the plan §12 specifies.
- The gate already auto-approves SAFE and ROUTINE and records both in the audit log.

## Test command

```
cd /c/projects/casper && ./.venv/Scripts/python.exe -m pytest -q
```

## Platform note (a real blind spot here)

The local suite runs on **Windows only**. The Unix `ps` branch and the Linux
`/etc/os-release` and `/proc/uptime` branches can only be exercised by mocking
`platform.system`. Every platform-specific path needs a mocked test, and the
mocked test must not merely re-implement the production code (see defect #3 —
that is exactly how the current mock went wrong). **A test that mocks the thing
it is testing proves nothing.** Prefer mocking the *boundary* (the subprocess
call, the file read) and letting the real parsing code run.

The venv runs **Python 3.14.3** even though `pyproject.toml` says
`requires-python = ">=3.12"` — fine, but do not use 3.13+-only syntax that
would break a 3.12 install.
