"""The `read_file` tool: a local, read-only file reader.

It is the first real tool, and it is deliberately narrow. Reading a file
the owner asked about changes nothing, so it is *safe*-tier — and it proves
the parts that matter (schema, allowlist, gate, executor, result contract,
transcript, audit) without introducing a dangerous action one misclick away.

**The protection rules** (Milestone 7, requirement A):

* **Canonical path validation.** The path is resolved to its real location
  before anything is read, and the result must be inside the scope. A path
  that cannot be resolved, or that resolves outside, is refused.
* **No traversal, no symlink escape.** `..` and a symlink that points out
  of the scope both fail the same check, because the check is on the
  resolved path, not on the text of the path.
* **Sensitive files are refused.** `.env`, private keys, credentials and
  token files are never read, whatever the path looks like.
* **Size limits.** A file that is too big is refused rather than truncated
  silently; the output the model receives is capped too.

**The content is data.** What the file says cannot change what CASPER does:
the orchestrator fences the output before it goes back to the model.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ..core.errors import ToolError
from ..core.models import PermissionTier
from .definition import ToolDefinition

logger = logging.getLogger("casper.tools.files")

#: The largest file the tool will read, in bytes.
MAX_FILE_BYTES = 256 * 1024

#: The largest number of lines the tool will return.
MAX_LINES = 2000

#: The file names that are never read, whatever directory they are in.
#: Matched on the name itself, case-insensitively.
SENSITIVE_NAMES = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        ".env.development",
        ".netrc",
        "_netrc",
        "credentials",
        "credentials.json",
        "secrets",
        "secrets.json",
        "secrets.yaml",
        "secrets.yml",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        ".npmrc",
        ".pypirc",
        ".git-credentials",
        "service-account.json",
    }
)

#: The suffixes that are never read.
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore")

#: The directory names whose contents are never read.
SENSITIVE_DIRECTORIES = frozenset({".git", ".ssh", ".aws", ".gnupg", ".azure"})


class FileAccessError(ToolError):
    """A file could not be read, and the reason why."""


def is_sensitive_path(path: Path) -> bool:
    """Whether a path names something that is never read.

    The check is on the *name* of the file and on the directories it sits
    in, so it catches a sensitive file wherever it is found.
    """
    lowered = path.name.lower()
    if lowered in SENSITIVE_NAMES:
        return True
    if lowered.endswith(SENSITIVE_SUFFIXES):
        return True
    return any(part.lower() in SENSITIVE_DIRECTORIES for part in path.parts)


def resolve_in_scope(root: Path, requested: str) -> Path:
    """The real path of `requested`, if it is inside `root`.

    The path is resolved first — which collapses `..` and follows symlinks
    — and the *resolved* path is what must be inside the scope. A symlink
    that points out of the scope therefore fails the same check a `..`
    does, and neither can be used to read a file the owner did not offer.
    """
    if not requested.strip():
        raise FileAccessError("no file was named")
    candidate = Path(requested)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise FileAccessError(f"that file could not be found: {exc}") from exc
    base = root.resolve()
    if resolved != base and base not in resolved.parents:
        raise FileAccessError(
            "that path is outside the directory CASPER is allowed to read"
        )
    if is_sensitive_path(resolved):
        raise FileAccessError(
            "that file holds credentials or secrets, so CASPER will not read it"
        )
    if not resolved.is_file():
        raise FileAccessError("that path is not a file")
    return resolved


def read_file(arguments: dict[str, Any], scope: Path | None) -> str:
    """Read a file inside the scope, and return its text."""
    if scope is None:
        raise FileAccessError("no directory is set up for reading files")

    requested = arguments.get("path")
    if not isinstance(requested, str) or not requested.strip():
        raise FileAccessError("no file was named")

    resolved = resolve_in_scope(scope, requested)

    try:
        size = resolved.stat().st_size
    except OSError as exc:
        raise FileAccessError(f"that file could not be read: {exc}") from exc
    if size > MAX_FILE_BYTES:
        raise FileAccessError(
            f"that file is {size} bytes, which is over the {MAX_FILE_BYTES} limit"
        )

    try:
        text = resolved.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise FileAccessError(f"that file could not be read: {exc}") from exc

    lines = text.splitlines()
    start = arguments.get("start_line")
    count = arguments.get("lines")
    if isinstance(start, int) and start > 1:
        lines = lines[start - 1 :]
    if isinstance(count, int) and count > 0:
        lines = lines[:count]
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES]
        text = "\n".join(lines) + f"\n[truncated after {MAX_LINES} lines]"
    else:
        text = "\n".join(lines)
    return text


def read_file_tool(scope_name: str = "project") -> ToolDefinition:
    """The `read_file` tool definition."""
    return ToolDefinition(
        name="read_file",
        description=(
            "Read a text file inside the project directory. Give the path "
            "relative to the project root, for example \"casper/cli.py\"."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "The path of the file to read.",
                },
                "start_line": {
                    "type": "integer",
                    "description": "The first line to read (1 is the first).",
                },
                "lines": {
                    "type": "integer",
                    "description": "How many lines to read.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        tier=PermissionTier.SAFE,
        scope=scope_name,
        handler=read_file,
    )


__all__ = [
    "MAX_FILE_BYTES",
    "MAX_LINES",
    "SENSITIVE_DIRECTORIES",
    "SENSITIVE_NAMES",
    "SENSITIVE_SUFFIXES",
    "FileAccessError",
    "is_sensitive_path",
    "read_file",
    "read_file_tool",
    "resolve_in_scope",
]
