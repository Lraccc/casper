"""The `process_list` tool: a read-only process snapshot.

It reads the machine's process table through `psutil` and returns a compact
text table: PID, name, memory use and CPU share, heaviest first.

* Tier: ROUTINE — auto-approves and announces itself.
* Scope: `system` — a scope with no filesystem path; the permission gate is
  the only guard.
* The tool is read-only and has no side effects: it spawns no subprocess, and
  it never reads a command line, which can carry a token or a password.

**The CPU figure is a short-window sample, not a lifetime average.** A process
that was busy a minute ago and is idle now legitimately reads `0.0`. A sample
that could not be taken reads `n/a` — never `0.0`, which would look like a
measured value.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import psutil

from ..core.errors import ToolError
from ..core.models import PermissionTier
from .definition import ToolDefinition

logger = logging.getLogger("casper.tools.process")

#: How many processes the listing shows at most.
MAX_PROCESSES = 50

#: The CPU sample window: the counter is primed, the tool waits, the counter
#: is read again.
CPU_SAMPLE_SECONDS = 0.5

#: The one placeholder for a value that could not be read.
NOT_AVAILABLE = "n/a"

#: The width of each column in the table.
_PID_WIDTH = 8
_NAME_WIDTH = 30
_MEMORY_WIDTH = 12
_CPU_WIDTH = 6

#: The rule under the header.
_SEPARATOR = "    " + "-" * 55


class ProcessListError(ToolError):
    """The process table could not be read."""


@dataclass(slots=True)
class _Process:
    """One process, as far as the listing could read it."""

    pid: int
    name: str
    rss: int | None
    cpu: float | None


def _read_processes() -> tuple[list[_Process], int]:
    """Read the process table into rows, largest first.

    The CPU share is a two-pass sample: `cpu_percent(interval=None)` reports
    the share since the previous call on the *same* process object, so the
    first call reads `0.0` — and there `0.0` means "not measured yet". The
    first pass therefore primes the counters and is discarded.

    Returns the rows and the number of processes that could not be read.

    **The rules.** A process that has exited is dropped: it is not there any
    more, and a row for it would be a lie — it is in neither count. A value
    that could not be read — the name of a protected process, the memory of
    one the OS refuses, the CPU sample of a busy one — shows `n/a` in its
    column instead, because the rest of the row is still true. A sample that
    could not be taken is never shown as `0.0`. A process the OS refuses
    outright, so that none of its values could be read, is dropped and
    counted.
    """
    try:
        processes = list(psutil.process_iter())
    except Exception as exc:
        raise ProcessListError(f"the process table could not be read: {exc}") from exc

    # Pass one: prime every counter. A process that cannot be primed is not
    # measurable, so its CPU figure reads `n/a`.
    primed: list[tuple[psutil.Process, bool, bool]] = []
    for process in processes:
        try:
            process.cpu_percent(interval=None)
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            continue  # It exited: it is not a row and not a failure.
        except Exception as exc:
            logger.debug(
                "process cpu could not be primed",
                extra={"context": {"pid": process.pid, "error": str(exc)}},
            )
            primed.append((process, False, True))
            continue
        primed.append((process, True, False))

    time.sleep(CPU_SAMPLE_SECONDS)

    # Pass two: the real readings.
    rows: list[_Process] = []
    skipped = 0
    for process, measurable, unprimed in primed:
        name: str | None = None
        rss: int | None = None
        cpu: float | None = None
        gone = False
        unreadable = unprimed
        readable = 0

        try:
            name = str(process.name())
            readable += 1
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            gone = True
        except Exception as exc:
            logger.debug(
                "process name could not be read",
                extra={"context": {"pid": process.pid, "error": str(exc)}},
            )
            unreadable = True

        if not gone:
            try:
                rss = int(process.memory_info().rss)
                readable += 1
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                gone = True
            except Exception as exc:
                logger.debug(
                    "process memory could not be read",
                    extra={"context": {"pid": process.pid, "error": str(exc)}},
                )
                unreadable = True

        if not gone and measurable:
            try:
                cpu = float(process.cpu_percent(interval=None))
                readable += 1
            except Exception as exc:
                logger.debug(
                    "process cpu could not be sampled",
                    extra={"context": {"pid": process.pid, "error": str(exc)}},
                )
                unreadable = True

        if gone:
            continue  # It exited mid-listing: in neither count.
        if unreadable:
            skipped += 1
        if readable == 0:
            # Nothing about this process could be read: there is no row to
            # show, so it is skipped rather than listed as three `n/a`s.
            continue

        rows.append(
            _Process(
                pid=int(process.pid),
                name=name or NOT_AVAILABLE,
                rss=rss,
                cpu=cpu,
            )
        )

    rows.sort(key=lambda row: row.rss if row.rss is not None else -1, reverse=True)
    return rows, skipped


def _format_row(row: _Process) -> str:
    """One row of the table."""
    name = row.name
    if len(name) > _NAME_WIDTH:
        name = name[: _NAME_WIDTH - 3] + "..."
    memory = NOT_AVAILABLE if row.rss is None else f"{row.rss / 1024 / 1024:.1f}"
    cpu = NOT_AVAILABLE if row.cpu is None else f"{row.cpu:.1f}"
    return (
        f"{row.pid:>{_PID_WIDTH}}  {name:<{_NAME_WIDTH}}  "
        f"{memory:>{_MEMORY_WIDTH}}  {cpu:>{_CPU_WIDTH}}"
    )


def process_list(arguments: dict[str, Any], scope: Any | None) -> str:
    """Return a text table of the running processes, heaviest first."""
    rows, skipped = _read_processes()
    count = len(rows)
    shown_rows = rows[:MAX_PROCESSES]
    shown = len(shown_rows)

    header = (
        f"{'PID':>{_PID_WIDTH}}  {'Name':<{_NAME_WIDTH}}  "
        f"{'Memory (MB)':>{_MEMORY_WIDTH}}  {'CPU%':>{_CPU_WIDTH}}"
    )
    lines: list[str] = []
    if count > shown:
        lines.append(f"{count} processes found, showing the {shown} largest by memory:")
    else:
        lines.append(f"{count} processes found, showing all {count}:")
    lines.append("")
    lines.append(header)
    lines.append(_SEPARATOR)
    for row in shown_rows:
        lines.append(_format_row(row))
    if skipped:
        lines.append(f"{skipped} processes could not be read and were skipped.")
    if count > shown:
        lines.append(f"{count - shown} more processes were not shown.")
    return "\n".join(lines)


def process_list_target_detail(arguments: dict[str, Any], scope: Any | None = None) -> str:
    """The announcement detail for the ROUTINE tier."""
    return "list: system processes"


def process_list_tool(scope_name: str = "system") -> ToolDefinition:
    """The `process_list` tool definition."""
    return ToolDefinition(
        name="process_list",
        description=(
            "List the running processes with their PID, name, memory use and "
            "CPU share, heaviest first. Read-only; no arguments."
        ),
        parameters={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        tier=PermissionTier.ROUTINE,
        scope=scope_name,
        handler=process_list,
        target_detail=process_list_target_detail,
    )


__all__ = [
    "ProcessListError",
    "process_list",
    "process_list_tool",
    "process_list_target_detail",
]
