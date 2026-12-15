"""The `system_info` tool: a read-only system snapshot.

It returns OS, hostname, architecture, uptime, memory and disk information.

* Tier: SAFE — fully auto, no prompt, no announcement.
* Scope: `system` — a scope with no filesystem path; the permission gate is
  the only guard.
* The tool is read-only and has no side effects.

**A field that cannot be read says so plainly, with the reason.** It never
shows a plausible-looking number, and it never says `unknown` — a word that
reads like a measured value. One section's failure does not lose the rest of
the snapshot, so the tool never raises for a partial failure.

Memory comes from `psutil`, uptime from `psutil`, and disk from
`shutil.disk_usage()` — the standard library already does that cross-platform,
so a dependency would add nothing.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import socket
import time
from pathlib import Path
from typing import Any

import psutil

from ..core.errors import ToolError
from ..core.models import PermissionTier
from .definition import ToolDefinition

logger = logging.getLogger("casper.tools.system")


class SystemInfoError(ToolError):
    """System information could not be obtained."""


def _format_uptime(seconds: int) -> str:
    """Format seconds as a human-readable uptime string."""
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)

    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if not parts:
        parts.append(f"{seconds}s")
    return " ".join(parts)


def _format_bytes(bytes_val: int) -> str:
    """Format bytes as human-readable string."""
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if bytes_val < 1024:
            return f"{bytes_val:.1f} {unit}"
        bytes_val /= 1024
    return f"{bytes_val:.1f} PB"


def _os_version() -> str:
    """Return a detailed OS version string."""
    system = platform.system()
    if system == "Windows":
        return f"Windows {platform.release()} {platform.version()}"
    elif system == "Darwin":
        return f"macOS {platform.mac_ver()[0]}"
    elif system == "Linux":
        try:
            with open("/etc/os-release", "r") as f:
                for line in f.readlines():
                    if line.startswith("PRETTY_NAME="):
                        return line.split("=", 1)[1].strip().strip('"')
        except OSError:
            pass
        return f"Linux {platform.release()}"
    return system


def _volume() -> str:
    """The volume the disk figures describe: the current drive's root on
    Windows, the root on Unix.

    Never raises: the volume is needed to *name* the disk section, so a
    failure here would cost the whole snapshot.
    """
    if platform.system() == "Windows":
        try:
            return Path.cwd().anchor
        except OSError:
            return os.path.abspath(os.sep)
    return "/"


def _memory_info() -> dict[str, str]:
    """The memory figures, as human-readable strings.

    The figures are **derived**, not psutil's own `used` and `percent`: psutil
    omits the speculative pages from `used` on macOS, so its `used` and its
    `percent` describe slightly different quantities there. Deriving both from
    `total` and `available` guarantees the three numbers agree everywhere.

    Raises whatever the source raises: the caller states the failure with its
    reason rather than showing a number it could not read.
    """
    mem = psutil.virtual_memory()
    total = int(mem.total)
    available = int(mem.available)
    used = total - available
    percent = (used / total * 100) if total else 0.0
    return {
        "total": _format_bytes(total),
        "used": _format_bytes(used),
        "available": _format_bytes(available),
        "percent": f"{percent:.1f}%",
    }


def _disk_info() -> dict[str, str]:
    """The disk figures for the volume, as human-readable strings.

    Raises whatever the source raises: the caller states the failure with its
    reason rather than showing a number it could not read.
    """
    usage = shutil.disk_usage(_volume())
    percent = (usage.used / usage.total * 100) if usage.total else 0.0
    return {
        "total": _format_bytes(usage.total),
        "used": _format_bytes(usage.used),
        "free": _format_bytes(usage.free),
        "percent": f"{percent:.1f}%",
    }


def _uptime() -> str:
    """The uptime, from psutil's boot time."""
    return _format_uptime(int(time.time() - psutil.boot_time()))


def _windows_uptime() -> str:
    """The uptime on Windows. The same source as everywhere else."""
    return _uptime()


def _unix_uptime() -> str:
    """The uptime on Unix. The same source as everywhere else."""
    return _uptime()


def _reason(exc: Exception) -> str:
    """The cause of a failure, as a sentence.

    `psutil.Error` overrides `__str__` to report only its structured
    attributes, so a bare `psutil.Error("the boot source failed")` stringifies
    to nothing. The message it was given is still in `args`, so it is used
    when the exception has nothing else to say.
    """
    text = str(exc)
    if text:
        return text
    if exc.args:
        return str(exc.args[0])
    return exc.__class__.__name__


def _memory_section() -> list[str]:
    """The memory section, or one line saying why it is unavailable."""
    try:
        mem = _memory_info()
    except Exception as exc:
        logger.warning("memory could not be read", extra={"context": {"error": _reason(exc)}})
        return [f"Memory: unavailable ({_reason(exc)})"]
    return [
        "Memory:",
        f"  Total:     {mem['total']}",
        f"  Used:      {mem['used']} ({mem['percent']})",
        f"  Available: {mem['available']}",
    ]


def _disk_section(volume: str) -> list[str]:
    """The disk section, or one line saying why it is unavailable."""
    try:
        disk = _disk_info()
    except Exception as exc:
        logger.warning(
            "disk could not be read",
            extra={"context": {"volume": volume, "error": _reason(exc)}},
        )
        return [f"Disk ({volume}): unavailable ({_reason(exc)})"]
    return [
        f"Disk ({volume}):",
        f"  Total: {disk['total']}",
        f"  Used:  {disk['used']} ({disk['percent']})",
        f"  Free:  {disk['free']}",
    ]


def _uptime_line() -> str:
    """The uptime line, or one line saying why it is unavailable."""
    try:
        if platform.system() == "Windows":
            uptime = _windows_uptime()
        else:
            uptime = _unix_uptime()
    except Exception as exc:
        logger.warning("uptime could not be read", extra={"context": {"error": _reason(exc)}})
        return f"Uptime: unavailable ({_reason(exc)})"
    return f"Uptime: {uptime}"


def system_info(arguments: dict[str, Any], scope: Any | None) -> str:
    """Return a text block with system information."""
    volume = _volume()
    lines = [
        f"OS: {_os_version()}",
        f"Hostname: {socket.gethostname()}",
        f"Architecture: {platform.machine()}",
        f"Python: {platform.python_version()}",
        _uptime_line(),
        "",
    ]
    lines.extend(_memory_section())
    lines.append("")
    lines.extend(_disk_section(volume))
    return "\n".join(lines)


def system_info_tool(scope_name: str = "system") -> ToolDefinition:
    """The `system_info` tool definition."""
    return ToolDefinition(
        name="system_info",
        description=(
            "Show system information: the operating system, hostname, uptime, "
            "memory and disk. Read-only; no arguments."
        ),
        parameters={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        tier=PermissionTier.SAFE,
        scope=scope_name,
        handler=system_info,
    )


__all__ = [
    "SystemInfoError",
    "system_info",
    "system_info_tool",
    "_format_uptime",
    "_format_bytes",
]
