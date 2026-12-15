"""The file tools: `read_file`, `write_file` and `list_files`.

They share one set of protection rules, because they share one directory:
the project scope.

* **Canonical path validation.** The path is resolved to its real location
  before anything is read, written or listed, and the result must be inside
  the scope. A path that cannot be resolved, or that resolves outside, is
  refused.
* **No traversal, no link escape.** `..` and a symlink or junction that
  points out of the scope fail the same check, because the check is on the
  resolved path, not on the text of the path.
* **Sensitive files are refused.** `.env`, private keys, credentials and
  token files are never read, written or listed, whatever the path looks
  like.
* **Size limits.** A file that is too big is refused rather than truncated
  silently; the output the model receives is capped too.

**`write_file` is CRITICAL-tier.** It creates and overwrites, so the owner
approves every write — naming the exact path and its size — and a stored
preference never answers for it.

**The content is data, and it is not copied anywhere.** What a file says
cannot change what CASPER does: the orchestrator fences the output before it
goes back to the model. What CASPER writes is not copied into the records
either — the audit log, the transcript and the run history keep the path,
not the content.
"""

from __future__ import annotations

import logging
import os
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

#: The token files that are never read. §9 requires them to be blocked.
SENSITIVE_TOKEN_NAMES = frozenset(
    {
        "token",
        "tokens",
        "token.json",
        "tokens.json",
        "token.txt",
        "access_tokens.json",
        "oauth_tokens.json",
        "refresh_tokens.json",
        "id_token",
        "id_token.json",
    }
)

#: The directory names whose contents are never read.
SENSITIVE_DIRECTORIES = frozenset({".git", ".ssh", ".aws", ".gnupg", ".azure"})

#: Why a sensitive path is refused. The same words whatever was asked for.
SENSITIVE_MESSAGE = "that file holds credentials or secrets, so CASPER will not access it"


class FileAccessError(ToolError):
    """A file could not be read, written or listed, and the reason why."""


def is_sensitive_path(path: Path) -> bool:
    """Whether a path names something that is never touched.

    The check is on every part of the path, not only on the last one, so a
    directory called `secrets` or `.env` is refused as surely as a file
    called `id_rsa` is. A sensitive file is refused wherever it is found,
    including through a link whose own name is innocent.
    """
    return _sensitive_parts(list(path.parts))


def _sensitive_parts(parts: list[str]) -> bool:
    """Whether these path parts name something that is never touched."""
    normalised = [_normalised_part(part) for part in parts]
    if normalised:
        # A Windows alternate data stream is written as "file:stream"; the
        # file it belongs to is what the check has to judge.
        normalised[-1] = normalised[-1].split(":", 1)[0]
    if any(
        part in SENSITIVE_NAMES or part in SENSITIVE_DIRECTORIES
        for part in normalised
    ):
        return True
    name = normalised[-1] if normalised else ""
    if name in SENSITIVE_TOKEN_NAMES:
        return True
    return name.endswith(SENSITIVE_SUFFIXES)


def _within_scope_parts(root: Path, path: Path) -> list[str]:
    """The parts of a path that lie inside the scope root.

    The scope root's own name is dropped. The root is the directory the
    owner chose to work in, so its name is not something CASPER may
    refuse — otherwise a project in a directory called "token" could be
    neither read nor listed, and the refusal would name a secret the
    owner never asked about.
    """
    try:
        return list(path.relative_to(root).parts)
    except ValueError:
        return list(path.parts)


def _normalised_part(part: str) -> str:
    """A path part as the file system will actually store it.

    Windows silently drops trailing spaces and dots from a name, so
    ".env " and ".env." both create a file called ".env". The check has to
    see the name that will really be on disk, or the rule is a suggestion.
    """
    return part.rstrip(" .").lower()


def resolve_in_scope(root: Path, requested: str) -> Path:
    """The real path of `requested`, if it is an existing file inside `root`.

    The path is resolved first — which collapses `..` and follows symlinks
    and junctions — and the *resolved* path is what must be inside the
    scope. A link that points out of the scope therefore fails the same
    check a `..` does, and neither can be used to reach a file the owner
    did not offer.
    """
    resolved = _resolve_existing(root, requested)
    if not resolved.is_file():
        raise FileAccessError("that path is not a file")
    return resolved


def _resolve_existing(root: Path, requested: str) -> Path:
    """The real path of an existing path inside `root`."""
    if not requested.strip():
        raise FileAccessError("no path was named")
    candidate = _absolute(root, requested)

    owner = _stream_owner(candidate)
    if owner is not None:
        # An alternate data stream belongs to a file, and the file is what
        # has to be judged — a stream on a link to a file outside the scope
        # would read outside the scope.
        _refuse_if_forbidden(root, owner, _resolve_owner(owner))
        return candidate

    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise FileAccessError(f"that path could not be found: {exc}") from exc
    _refuse_if_forbidden(root, candidate, resolved)
    return resolved


def resolve_in_scope_for_write(root: Path, requested: str) -> Path:
    """The real path of `requested`, if writing to it stays inside `root`.

    The file itself may not exist yet, but its parent must, and the parent
    must be inside the scope. An existing file — or a link to one — is
    resolved all the way, so a link that points out of the scope fails the
    same check a `..` does, and a dangling link is refused rather than
    followed to somewhere it names.
    """
    if not requested.strip():
        raise FileAccessError("no path was named")
    candidate = _absolute(root, requested)

    # The name is judged before the path is resolved, so a sensitive file
    # says it holds secrets rather than that some directory was missing.
    if _sensitive_parts(_within_scope_parts(root.resolve(), candidate)):
        raise FileAccessError(SENSITIVE_MESSAGE)

    owner = _stream_owner(candidate)
    if owner is not None:
        # An alternate data stream belongs to a file. The file is what has
        # to be judged: a stream on a link to a file outside the scope
        # would write outside the scope, and the stream path itself
        # resolves to nothing that shows it.
        _refuse_if_forbidden(root, owner, _resolve_owner(owner))
        return candidate

    if os.path.lexists(candidate):
        # The target exists, or is a link to something: resolve it all the
        # way, so a link out of the scope is caught before anything is
        # written through it.
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise FileAccessError(f"that path could not be found: {exc}") from exc
    else:
        # The file is new: resolve the parent strictly, then append the
        # name. The parent is the only thing that can escape.
        try:
            parent = candidate.parent.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise FileAccessError(
                f"the parent directory does not exist: {candidate.parent}"
            ) from exc
        if not parent.is_dir():
            raise FileAccessError(
                f"the parent path is not a directory: {candidate.parent}"
            )
        resolved = parent / candidate.name

    _refuse_if_forbidden(root, candidate, resolved)
    return resolved


def _stream_owner(candidate: Path) -> Path | None:
    """The file an alternate data stream belongs to, or None.

    Windows writes a stream as "file:stream". The colon is part of the
    *name*, so the path resolves as an ordinary file with a strange name
    and nothing about it points at the file the stream really belongs to.
    The owner is therefore taken apart by hand and judged instead.

    None when the path is not a stream, and on POSIX, where a colon is an
    ordinary character in a name.
    """
    if os.name != "nt":
        return None
    name = candidate.name
    if ":" not in name:
        return None
    owner = name.split(":", 1)[0]
    if not owner:
        # A name that *starts* with a colon names no owner at all. It is
        # not a stream, and `with_name("")` would raise a raw ValueError
        # that the approval prompt does not recognise — so the prompt
        # would collapse to the bare tool name and the owner would approve
        # a write without being told what it was.
        return None
    return candidate.with_name(owner)


def _resolve_owner(owner: Path) -> Path:
    """Where the file that owns a stream really is.

    The owner may not exist yet — writing a stream to a name that is not
    there creates the file. Its *parent* is what can be out of the scope,
    so the parent is resolved and the name appended, exactly as for any
    other new file.
    """
    if os.path.lexists(owner):
        try:
            return owner.resolve(strict=True)
        except (OSError, RuntimeError):
            return owner
    try:
        parent = owner.parent.resolve(strict=True)
    except (OSError, RuntimeError):
        return owner
    return parent / owner.name


def resolve_in_scope_for_dir(root: Path, requested: str) -> Path:
    """The real path of `requested`, if it is an existing directory inside `root`."""
    resolved = _resolve_existing(root, requested)
    if not resolved.is_dir():
        raise FileAccessError("that path is not a directory")
    return resolved


def _absolute(root: Path, requested: str) -> Path:
    """The requested path, made absolute against the scope."""
    candidate = Path(requested)
    if "\x00" in requested:
        # A null byte makes every file-system call raise a raw ValueError,
        # which the approval prompt does not recognise — so the prompt would
        # collapse to the bare tool name and the owner would approve a write
        # without being told what it was.
        raise FileAccessError("that path contains a null character")
    if candidate.drive and not candidate.is_absolute():
        # "C:evil.txt" is relative to the C drive's *current directory*, not
        # to the scope. Joining it would silently drop the drive and write
        # "evil.txt" instead — a near miss of what was asked for.
        raise FileAccessError(
            f"that path names the drive {candidate.drive}, not the project directory"
        )
    if not candidate.is_absolute():
        candidate = root / candidate
    return candidate


def _refuse_if_forbidden(root: Path, candidate: Path, resolved: Path) -> None:
    """Whether the path may be touched at all, and the reason it may not."""
    base = root.resolve()
    if not _inside_scope(base, resolved):
        raise FileAccessError(
            "that path is outside the directory CASPER is allowed to access"
        )
    # Both names are judged: the one that was asked for, and the one the
    # path really points at. A link called "notes.txt" that points at
    # ".env" is caught by the second; a link *called* ".env" by the first.
    #
    # Only the parts inside the scope are judged. The scope root's own
    # name is not: the root is the directory the owner chose to work in,
    # so its name is not something CASPER may refuse — otherwise a project
    # in a directory called "token" could be neither read nor listed, and
    # the refusal would name a secret the owner never asked about.
    if resolved != base and (
        _sensitive_parts(_within_scope_parts(base, candidate))
        or _sensitive_parts(_within_scope_parts(base, resolved))
    ):
        raise FileAccessError(SENSITIVE_MESSAGE)
    _refuse_if_hardlinked(resolved)


def _refuse_if_hardlinked(resolved: Path) -> None:
    """Refuse a file that is hardlinked anywhere else.

    A hardlink has no target path — it *is* the same file, under a second
    name. The scope check cannot see through it, because the name inside the
    scope really is inside the scope; but the file it names may also live
    somewhere else entirely, and a write through one name changes both. A
    file with more than one link has no single owner, so CASPER will not
    touch it.

    Only a regular file is checked. A directory reports at least two links
    on Linux — itself and its parent's entry for it — so counting links
    there would refuse every directory and break `list_files` outright.
    """
    if not resolved.is_file():
        return
    try:
        links = resolved.stat().st_nlink
    except OSError:
        # The file cannot be stat'd; the caller reports it better than we can.
        return
    if links > 1:
        raise FileAccessError(
            "that file is linked to more than one place, so CASPER will not "
            "change it"
        )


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


def list_files(arguments: dict[str, Any], scope: Path | None) -> str:
    """List a directory inside the scope, and return its text."""
    if scope is None:
        raise FileAccessError("no directory is set up for listing files")

    requested = arguments.get("path", ".")
    if not isinstance(requested, str):
        raise FileAccessError("the path must be a string")
    if not requested.strip():
        requested = "."

    resolved = resolve_in_scope_for_dir(scope, requested)
    base = scope.resolve()

    try:
        entries = []
        for entry in sorted(resolved.iterdir()):
            if _sensitive_parts(_within_scope_parts(base, entry)):
                # A file CASPER would refuse to read is not listed either:
                # the listing says exactly what may be read, and no more.
                continue
            target = _resolve_for_listing(entry)
            if target is None:
                # A link that points at nothing, or one that loops. The
                # reader refuses it, so the listing does not advertise it.
                continue
            if _inside_scope(base, target) and _sensitive_parts(
                _within_scope_parts(base, target)
            ):
                # The entry's own name is innocent, but it points at a
                # sensitive file. The reader refuses it for that reason —
                # and a listing that names it teaches the model that the
                # file is there and that reading it was refused for
                # secrecy, which is exactly the signal that invites a
                # retry under a second name.
                continue
            relative = entry.relative_to(base)
            if entry.is_dir():
                entries.append(f"{relative}/")
            elif entry.is_file():
                if _is_readable(target):
                    entries.append(f"{relative}")
                # A hardlinked file is refused for reading, so it is not
                # listed either: the listing says exactly what may be read.
            # Anything else — a pipe, a device — cannot be read as a file,
            # so it is not listed either.
        return "\n".join(entries) if entries else "(empty)"
    except OSError as exc:
        raise FileAccessError(f"that directory could not be listed: {exc}") from exc


def _resolve_for_listing(entry: Path) -> Path | None:
    """Where an entry really points, or None if it points at nothing.

    The listing asks the reader the same question. A link that cannot be
    resolved — a dangling link, or one that loops — is refused by the
    reader, so it is not listed either.
    """
    try:
        return entry.resolve(strict=True)
    except (OSError, RuntimeError):
        return None


def _inside_scope(base: Path, path: Path) -> bool:
    """Whether a path is the scope root, or lies inside it."""
    return path == base or base in path.parents


def _is_readable(target: Path) -> bool:
    """Whether the file tools would let this file be read.

    The listing and the reader must agree. A file the reader refuses — a
    hardlink, say, which names a file that also lives somewhere else — is
    not listed, or the listing promises something the reader will not do.

    The count is read from the *target*, so a link to a hardlinked file is
    caught as well as a hardlink itself.
    """
    try:
        return target.stat().st_nlink <= 1
    except OSError:
        return False


def list_target_detail(arguments: dict[str, Any], scope: Path | None = None) -> str:
    """The directory being listed, for the announcement."""
    requested = arguments.get("path", ".")
    if not isinstance(requested, str) or not requested.strip():
        requested = "."
    return f"list: {requested.strip()}"


def list_files_tool(scope_name: str = "project") -> ToolDefinition:
    """The `list_files` tool definition."""
    return ToolDefinition(
        name="list_files",
        description=(
            "List files and directories inside the project directory. "
            "Give the path relative to the project root, for example "
            "\"casper/tools\" or \".\" for the root. Files that hold "
            "credentials are not listed."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "The directory to list (default: project root).",
                    "default": ".",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
        tier=PermissionTier.ROUTINE,
        scope=scope_name,
        handler=list_files,
        target_detail=list_target_detail,
    )


def write_file(arguments: dict[str, Any], scope: Path | None) -> str:
    """Write a file inside the scope, and return a confirmation."""
    if scope is None:
        raise FileAccessError("no directory is set up for writing files")

    requested = arguments.get("path")
    if not isinstance(requested, str) or not requested.strip():
        raise FileAccessError("no file was named")

    content = arguments.get("content")
    if not isinstance(content, str):
        raise FileAccessError("the content must be a string")

    try:
        payload = content.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise FileAccessError(
            f"the content cannot be written as text: {exc}"
        ) from exc
    if len(payload) > MAX_FILE_BYTES:
        raise FileAccessError(
            f"the content is {len(payload)} bytes, which is over the "
            f"{MAX_FILE_BYTES} limit"
        )

    resolved = resolve_in_scope_for_write(scope, requested)
    existed = resolved.exists()
    if existed and not resolved.is_file():
        raise FileAccessError("that path exists and is not a file")

    try:
        # newline="\n" so the bytes on disk are exactly the bytes counted
        # above, whatever the platform's own line endings would do to them.
        resolved.write_text(content, encoding="utf-8", newline="\n")
    except OSError as exc:
        raise FileAccessError(f"the file could not be written: {exc}") from exc

    action = "overwritten" if existed else "created"
    relative = _relative_to_scope(resolved, scope)
    logger.info(
        "file written",
        extra={
            "context": {
                "path": relative,
                "bytes": len(payload),
                "action": action,
            }
        },
    )
    return f"File {action}: {relative} ({len(payload)} bytes)"


def write_target_detail(arguments: dict[str, Any], scope: Path | None = None) -> str:
    """The exact path, the size, and whether it will overwrite something.

    The owner approves a write on the strength of this line, so it names
    the path the write will actually land on, the number of bytes, and —
    when the target is already there — that the write will replace what is
    in it. A target that holds credentials is named as such, so the owner
    is not asked to approve a write to a secret without being told what it
    is.

    This never raises. A prompt that falls back to the bare tool name tells
    the owner nothing about what they are approving, so every failure here
    keeps the path and the size and drops only the extra.
    """
    requested = arguments.get("path")
    path = requested.strip() if isinstance(requested, str) else ""
    content = arguments.get("content")
    size = _content_size(content)
    detail = f"write: {path} ({size} bytes)"

    if not path or scope is None:
        return detail
    try:
        resolved = resolve_in_scope_for_write(scope, path)
    except FileAccessError as exc:
        # The path will be refused by the tool; the owner still sees what
        # was asked for, and why it will not happen.
        if str(exc) == SENSITIVE_MESSAGE:
            detail += " — this file holds credentials or secrets"
        return detail
    # The name the owner approves must be the name the write lands on: a
    # link inside the scope may point at a file under another name.
    detail = f"write: {_relative_to_scope(resolved, scope)} ({size} bytes)"
    if resolved.is_file():
        detail += " — this will overwrite an existing file"
    return detail


def _content_size(content: Any) -> int:
    """The size of the payload in bytes, or in characters if it cannot be encoded.

    A lone surrogate survives the provider's JSON parsing, and encoding one
    raises. The count is still wanted for the prompt, so it falls back to
    the character count rather than failing the whole prompt.
    """
    if not isinstance(content, str):
        return 0
    try:
        return len(content.encode("utf-8"))
    except UnicodeEncodeError:
        return len(content)


def write_file_tool(scope_name: str = "project") -> ToolDefinition:
    """The `write_file` tool definition."""
    return ToolDefinition(
        name="write_file",
        description=(
            "Write or overwrite a text file inside the project directory. "
            "Give the path relative to the project root, for example "
            "\"casper/new_file.txt\". The content is provided as a string. "
            "The owner approves every write, and files that hold credentials "
            "are never written."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "The path of the file to write.",
                },
                "content": {
                    "type": "string",
                    "description": "The content to write.",
                },
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
        tier=PermissionTier.CRITICAL,
        scope=scope_name,
        handler=write_file,
        target_detail=write_target_detail,
    )


def _relative_to_scope(resolved: Path, scope: Path) -> str:
    """The path as the owner would name it: relative to the scope."""
    try:
        return str(resolved.relative_to(scope.resolve()))
    except ValueError:
        return str(resolved)


__all__ = [
    "MAX_FILE_BYTES",
    "MAX_LINES",
    "SENSITIVE_DIRECTORIES",
    "SENSITIVE_NAMES",
    "SENSITIVE_SUFFIXES",
    "SENSITIVE_TOKEN_NAMES",
    "FileAccessError",
    "is_sensitive_path",
    "list_files",
    "list_files_tool",
    "list_target_detail",
    "read_file",
    "read_file_tool",
    "resolve_in_scope",
    "resolve_in_scope_for_dir",
    "resolve_in_scope_for_write",
    "write_file",
    "write_file_tool",
    "write_target_detail",
]
