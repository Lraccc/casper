"""Tests for the extended file tools: write_file, list_files.

These cover the file-operation security requirements from the Milestone 8
plan: scope enforcement, sensitive file protection, overwrite prompting,
size limits, parent directory existence, symlink/junction escape rejection,
the CRITICAL approval gate, and the audit trail.

**One test needs a privilege on Windows.**
Creating a symbolic link needs `SeCreateSymbolicLinkPrivilege`, which
Windows refuses with `WinError 1314` without it — an elevated shell, or
Developer Mode. Without it those tests skip and say why; the junction tests
cover the same escape on every host and need no privilege at all.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from casper.agents.definition import AgentDefinition
from casper.core.errors import ToolError
from casper.core.logging import MASK
from casper.core.models import Decision, PermissionTier, ToolCall
from casper.permissions.audit import AuditLog
from casper.permissions.gate import PermissionGate
from casper.providers.events import EventKind, ProviderEvent, ToolCallRequest
from casper.tools.executor import ToolExecutor
from casper.tools.files import (
    MAX_FILE_BYTES,
    FileAccessError,
    list_files,
    list_files_tool,
    read_file,
    resolve_in_scope,
    write_file,
    write_file_tool,
)
from casper.tools.registry import ToolRegistry


def call(name: str, arguments: dict | None = None, agent: str = "developer") -> ToolCall:
    """A tool call, as the orchestrator would build it."""
    return ToolCall(
        call_id="call_1",
        name=name,
        arguments=arguments or {},
        agent=agent,
    )


def _make_junction(link: Path, target: Path) -> bool:
    """Point a directory junction at `target`. False if it cannot be made."""
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def _symlink_or_skip(link: Path, target: Path) -> None:
    """Make a symlink, or skip the test that needs it."""
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(
            "symlinks need SeCreateSymbolicLinkPrivilege on Windows "
            "(run elevated, or turn on Developer Mode): "
            f"{exc}"
        )


def _make_hardlink(link: Path, target: Path) -> bool:
    """Point a hard link at `target`. False if it cannot be made.

    A hard link needs no privilege on Windows — `mklink /H` is a plain
    file-system operation.
    """
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/H", str(link), str(target)],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def _short_name(path: Path) -> str | None:
    """The 8.3 short name of a path, or None if it has none.

    Windows keeps a short alias for every file, so "credentials.json" can
    also be named "CREDEN~1.JSO". The alias reaches the same file, so a
    check that only ever sees the alias would miss the secret behind it.

    None on a system that has no short names — POSIX has none, and
    `ctypes.windll` exists only on Windows.
    """
    if not hasattr(ctypes, "windll"):
        return None
    kernel = ctypes.windll.kernel32
    buffer = ctypes.create_unicode_buffer(260)
    if not kernel.GetShortPathNameW(str(path), buffer, 260):
        return None
    return Path(buffer.value).name


class TestResolveInScope:
    """The shared resolution function used by all file tools."""

    def test_inside_scope(self, tmp_path):
        target = tmp_path / "sub" / "file.txt"
        target.parent.mkdir(parents=True)
        target.write_text("hello")
        resolved = resolve_in_scope(tmp_path, "sub/file.txt")
        assert resolved == target

    def test_outside_scope_via_traversal(self, tmp_path):
        outside = tmp_path.parent / "secret.txt"
        outside.write_text("secret")
        with pytest.raises(FileAccessError, match="outside the directory"):
            resolve_in_scope(tmp_path, f"../{outside.name}")

    def test_symlink_escape(self, tmp_path):
        outside = tmp_path.parent / "secret.txt"
        outside.write_text("secret")
        link = tmp_path / "link.txt"
        _symlink_or_skip(link, outside)
        with pytest.raises(FileAccessError, match="outside the directory"):
            resolve_in_scope(tmp_path, "link.txt")

    def test_junction_escape(self, tmp_path):
        """Windows can make a link without symlink privileges.

        The check is on the resolved path, so a junction that points out of
        the scope fails the same check a `..` does.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("secret", encoding="utf-8")
        link = scope / "link"
        if not _make_junction(link, outside):
            pytest.skip("neither symlinks nor junctions are available here")
        with pytest.raises(FileAccessError, match="outside the directory"):
            resolve_in_scope(scope, "link/secret.txt")

    def test_sensitive_file_blocked(self, tmp_path):
        env = tmp_path / ".env"
        env.write_text("SECRET=1")
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            resolve_in_scope(tmp_path, ".env")

    def test_sensitive_suffix_blocked(self, tmp_path):
        key = tmp_path / "server.pem"
        key.write_text("key")
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            resolve_in_scope(tmp_path, "server.pem")

    def test_sensitive_directory_blocked(self, tmp_path):
        git = tmp_path / ".git" / "config"
        git.parent.mkdir()
        git.write_text("git config")
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            resolve_in_scope(tmp_path, ".git/config")

    def test_a_sensitive_name_used_as_a_directory_is_blocked(self, tmp_path):
        """`secrets/` and `credentials/` are common directory names.

        Only checking the *last* component of the path would let their
        contents be read and written.
        """
        for name in ("secrets", "credentials", ".env"):
            directory = tmp_path / name
            directory.mkdir()
            target = directory / "token.json"
            target.write_text('{"api_key":"sk-live-SECRET"}')
            with pytest.raises(FileAccessError, match="credentials or secrets"):
                resolve_in_scope(tmp_path, f"{name}/token.json")

    def test_a_sensitive_name_in_the_middle_is_blocked(self, tmp_path):
        """The check is on every part, not only on the last one."""
        directory = tmp_path / "secrets" / "deeper"
        directory.mkdir(parents=True)
        target = directory / "token.json"
        target.write_text("x")
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            resolve_in_scope(tmp_path, "secrets/deeper/token.json")

    def test_the_scope_root_is_not_judged_against_the_sensitive_rules(self, tmp_path):
        """The scope root's own name is not something CASPER may refuse.

        The root is the directory the owner chose to work in. If its name
        were judged, a project in a directory called "token" could be
        neither read nor listed, and the refusal would name a secret the
        owner never asked about.
        """
        for name in ("token", "tokens", "secrets", "credentials", ".ssh"):
            scope = tmp_path / name
            scope.mkdir()
            (scope / "hello.txt").write_text("hello")
            assert read_file({"path": "hello.txt"}, scope) == "hello"
            assert "hello.txt" in list_files({"path": "."}, scope)

    def test_a_sensitive_name_inside_the_scope_is_still_refused(self, tmp_path):
        """The exemption is the root alone, not the root's contents."""
        scope = tmp_path / "project"
        scope.mkdir()
        (scope / "secrets").mkdir()
        (scope / "secrets" / "token.json").write_text("x")
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            resolve_in_scope(scope, "secrets/token.json")

    def test_a_link_named_like_a_secret_is_blocked(self, tmp_path):
        """The name that was asked for is judged, not only the target."""
        target = tmp_path / "notes.txt"
        target.write_text("hello")
        link = tmp_path / ".env"
        _symlink_or_skip(link, target)
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            resolve_in_scope(tmp_path, ".env")

    def test_a_junction_named_like_a_secret_is_blocked(self, tmp_path):
        """The same case, as a junction — which needs no privilege.

        The junction's own name is sensitive, so the name that was asked
        for must be judged even though the target is innocent.
        """
        scope = tmp_path / "scope"
        scope.mkdir()
        real = scope / "real"
        real.mkdir()
        (real / "target.txt").write_text("hello")
        link = scope / ".env"
        if not _make_junction(link, real):
            pytest.skip("neither symlinks nor junctions are available here")
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            resolve_in_scope(scope, ".env/target.txt")

    def test_a_link_pointing_at_a_secret_is_blocked(self, tmp_path):
        """The path the link *points at* is judged, not only its own name.

        A link called "notes.txt" that points at ".ssh/keys" has an innocent
        name and a secret target. The name that was asked for cannot catch
        that, so the resolved path has to be judged as well.
        """
        scope = tmp_path / "scope"
        scope.mkdir()
        ssh = scope / ".ssh"
        ssh.mkdir()
        (ssh / "keys").write_text("SECRET")
        link = scope / "notes.txt"
        if not _make_junction(link, ssh):
            pytest.skip("neither symlinks nor junctions are available here")
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            resolve_in_scope(scope, "notes.txt/keys")

    def test_nonexistent_refused(self, tmp_path):
        with pytest.raises(FileAccessError, match="could not be found"):
            resolve_in_scope(tmp_path, "missing.txt")

    def test_directory_not_file(self, tmp_path):
        sub = tmp_path / "sub"
        sub.mkdir()
        with pytest.raises(FileAccessError, match="not a file"):
            resolve_in_scope(tmp_path, "sub")


class TestReadFile:
    """The existing read_file tool — sanity checks only."""

    def test_read_ok(self, tmp_path):
        f = tmp_path / "hello.txt"
        f.write_text("world")
        out = read_file({"path": "hello.txt"}, tmp_path)
        assert out == "world"

    def test_size_limit(self, tmp_path):
        f = tmp_path / "big.txt"
        f.write_text("x" * (MAX_FILE_BYTES + 1))
        with pytest.raises(FileAccessError, match="over the.*limit"):
            read_file({"path": "big.txt"}, tmp_path)

    def test_a_short_name_alias_cannot_reach_a_secret(self, tmp_path):
        """The same alias, read rather than written."""
        secret = tmp_path / "credentials.json"
        secret.write_text('{"api_key":"sk-live-SECRET"}')
        alias = _short_name(secret)
        if alias is None or alias.lower() == "credentials.json":
            pytest.skip("this file system has no 8.3 short names")
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            read_file({"path": alias}, tmp_path)

    def test_line_slicing(self, tmp_path):
        f = tmp_path / "lines.txt"
        f.write_text("line1\nline2\nline3\nline4\n")
        out = read_file({"path": "lines.txt", "start_line": 2, "lines": 2}, tmp_path)
        assert out == "line2\nline3"


class TestWriteFile:
    """The new write_file tool — CRITICAL tier."""

    def test_write_new_file(self, tmp_path):
        out = write_file({"path": "new.txt", "content": "hello"}, tmp_path)
        assert "created" in out
        assert (tmp_path / "new.txt").read_text() == "hello"

    def test_overwrite_existing(self, tmp_path):
        f = tmp_path / "existing.txt"
        f.write_text("old")
        out = write_file({"path": "existing.txt", "content": "new"}, tmp_path)
        assert "overwritten" in out
        assert f.read_text() == "new"

    def test_overwrite_is_a_file_check(self, tmp_path):
        d = tmp_path / "adir"
        d.mkdir()
        with pytest.raises(FileAccessError, match="not a file"):
            write_file({"path": "adir", "content": "x"}, tmp_path)

    def test_a_short_name_alias_cannot_reach_a_secret(self, tmp_path):
        """The alias of a sensitive file is refused, not just its real name.

        Windows lets "credentials.json" be named "CREDEN~1.JSO". The alias
        reaches the very same file, so a write through it would change the
        secret while the check saw an innocent name.
        """
        secret = tmp_path / "credentials.json"
        secret.write_text('{"api_key":"sk-live-SECRET"}')
        alias = _short_name(secret)
        if alias is None or alias.lower() == "credentials.json":
            pytest.skip("this file system has no 8.3 short names")
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            write_file({"path": alias, "content": "overwritten"}, tmp_path)
        assert secret.read_text() == '{"api_key":"sk-live-SECRET"}'

    def test_content_size_limit(self, tmp_path):
        with pytest.raises(FileAccessError, match="over the.*limit"):
            write_file({"path": "big.txt", "content": "x" * (MAX_FILE_BYTES + 1)}, tmp_path)

    def test_the_limit_counts_bytes_not_characters(self, tmp_path):
        """A multi-byte character is more than one byte."""
        content = "€" * (MAX_FILE_BYTES // 3 + 1)
        with pytest.raises(FileAccessError, match="over the.*limit"):
            write_file({"path": "big.txt", "content": content}, tmp_path)

    def test_parent_missing_refused(self, tmp_path):
        with pytest.raises(FileAccessError, match="parent directory does not exist"):
            write_file({"path": "missing/sub.txt", "content": "x"}, tmp_path)

    def test_the_parent_must_be_a_directory(self, tmp_path):
        """A file is not a directory, however it is named."""
        (tmp_path / "afile.txt").write_text("x")
        with pytest.raises(FileAccessError, match="parent path is not a directory"):
            write_file({"path": "afile.txt/child.txt", "content": "x"}, tmp_path)

    def test_a_drive_relative_path_is_refused(self, tmp_path):
        """`C:evil.txt` names the drive's own directory, not the project.

        Joining it would silently drop the drive and write `evil.txt`
        instead — a near miss of what was asked for.
        """
        with pytest.raises(FileAccessError, match="names the drive"):
            write_file({"path": "C:evil.txt", "content": "x"}, tmp_path)

    def test_scope_escape(self, tmp_path):
        outside = tmp_path.parent / "secret.txt"
        with pytest.raises(FileAccessError, match="outside the directory"):
            write_file({"path": f"../{outside.name}", "content": "x"}, tmp_path)

    def test_traversal_through_a_subdirectory_escapes(self, tmp_path):
        """`..` inside the path is collapsed before the scope is checked."""
        scope = tmp_path / "project"
        scope.mkdir()
        (scope / "sub").mkdir()
        with pytest.raises(FileAccessError, match="outside the directory"):
            write_file({"path": "sub/../../escape.txt", "content": "x"}, tmp_path)

    def test_symlink_escape(self, tmp_path):
        outside = tmp_path.parent / "secret.txt"
        outside.write_text("secret")
        link = tmp_path / "link.txt"
        _symlink_or_skip(link, outside)
        with pytest.raises(FileAccessError, match="outside the directory"):
            write_file({"path": "link.txt", "content": "x"}, tmp_path)

    def test_junction_escape(self, tmp_path):
        """A junction cannot be used to write outside the scope."""
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        link = scope / "link"
        if not _make_junction(link, outside):
            pytest.skip("neither symlinks nor junctions are available here")
        with pytest.raises(FileAccessError, match="outside the directory"):
            write_file({"path": "link/escape.txt", "content": "x"}, scope)
        assert not (outside / "escape.txt").exists()

    def test_a_dangling_link_is_refused(self, tmp_path):
        """A link to nothing is refused rather than followed."""
        link = tmp_path / "link.txt"
        _symlink_or_skip(link, tmp_path / "missing.txt")
        with pytest.raises(FileAccessError, match="could not be found"):
            write_file({"path": "link.txt", "content": "x"}, tmp_path)

    def test_a_dangling_junction_is_refused(self, tmp_path):
        """The same case, as a junction — which needs no privilege."""
        scope = tmp_path / "project"
        scope.mkdir()
        link = scope / "dangling"
        if not _make_junction(link, tmp_path / "nowhere"):
            pytest.skip("neither symlinks nor junctions are available here")
        with pytest.raises(FileAccessError, match="parent directory does not exist"):
            write_file({"path": "dangling/child.txt", "content": "x"}, scope)

    def test_a_dangling_link_is_resolved_before_anything_is_written(self, tmp_path):
        """The leaf is resolved, not just its parent.

        A link inside the scope that points at a file outside the scope,
        which does not exist yet, is *dangling*. The file system says such
        a link does not exist — but it does, and writing through it would
        create the file outside the scope.

        So the branch that decides whether the leaf is resolved has to ask
        whether the link *exists*, not whether its target does. The check
        is on that distinction alone, so it is exercised by mocking it: a
        real dangling symlink needs a privilege this host does not have,
        and a dangling junction is refused by the parent check for an
        unrelated reason.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        link = scope / "escape.txt"

        real_lexists = os.path.lexists
        real_exists = Path.exists

        def lexists_says_true(path):
            return str(path) == str(link) or real_lexists(path)

        def exists_says_false(path):
            return False if str(path) == str(link) else real_exists(path)

        os.path.lexists = lexists_says_true
        Path.exists = exists_says_false
        try:
            with pytest.raises(FileAccessError, match="could not be found"):
                write_file({"path": "escape.txt", "content": "PWNED"}, scope)
        finally:
            os.path.lexists = real_lexists
            Path.exists = real_exists
        assert not (outside / "escape.txt").exists()
        assert list(scope.iterdir()) == []

    def test_a_directory_is_not_mistaken_for_a_hardlinked_file(self, tmp_path):
        """The link count of a directory is not the link count of a file.

        On Linux a directory reports at least two links — itself and the
        parent's entry for it — so a check that counted links without
        asking whether the path is a regular file would refuse every
        directory and break `list_files` outright.

        The link count is faked, because on Windows a directory reports
        one and the test would otherwise pass either way.
        """
        directory = tmp_path / "sub"
        directory.mkdir()
        original = Path.stat

        def posix_stat(self, *args, **kwargs):
            result = original(self, *args, **kwargs)
            if self.is_dir():
                return type(
                    "Stat",
                    (),
                    {
                        "st_mode": result.st_mode,
                        "st_size": result.st_size,
                        "st_mtime": result.st_mtime,
                        "st_nlink": 2,
                    },
                )()
            return result

        Path.stat = posix_stat
        try:
            listed = list_files({"path": "sub"}, tmp_path)
        finally:
            Path.stat = original
        assert listed == "(empty)"

    def test_a_hardlinked_file_is_refused(self, tmp_path):
        """A hard link names a file that also lives somewhere else.

        The name inside the scope really is inside the scope, so the scope
        check cannot see through it — but the file it names may be outside,
        and a write through one name changes both.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "secret.txt"
        outside.write_text("ORIGINAL")
        link = scope / "link.txt"
        if not _make_hardlink(link, outside):
            pytest.skip("hard links are not available here")
        with pytest.raises(FileAccessError, match="linked to more than one place"):
            write_file({"path": "link.txt", "content": "PWNED"}, scope)
        assert outside.read_text() == "ORIGINAL"

    def test_a_hardlinked_sensitive_file_is_refused(self, tmp_path):
        """A hard link must not be a way to overwrite a private key."""
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "id_rsa"
        outside.write_text("PRIVATE KEY")
        link = scope / "notes.txt"
        if not _make_hardlink(link, outside):
            pytest.skip("hard links are not available here")
        with pytest.raises(FileAccessError):
            write_file({"path": "notes.txt", "content": "PWNED"}, scope)
        assert outside.read_text() == "PRIVATE KEY"

    def test_a_hardlinked_file_cannot_be_read(self, tmp_path):
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "secret.txt"
        outside.write_text("ORIGINAL")
        link = scope / "link.txt"
        if not _make_hardlink(link, outside):
            pytest.skip("hard links are not available here")
        with pytest.raises(FileAccessError, match="linked to more than one place"):
            read_file({"path": "link.txt"}, scope)

    def test_sensitive_path_blocked(self, tmp_path):
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            write_file({"path": ".env", "content": "x"}, tmp_path)

    def test_sensitive_directory_blocked(self, tmp_path):
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            write_file({"path": ".ssh/id_rsa", "content": "x"}, tmp_path)

    def test_a_trailing_space_or_dot_does_not_hide_a_sensitive_name(self, tmp_path):
        """Windows drops trailing spaces and dots from a name.

        So ".env " and ".env." both create a file called ".env" — the rule
        has to judge the name that will really be on disk, or ".env " would
        write a real .env past the check.
        """
        for index, name in enumerate((".env ", ".env.", ".env..")):
            scope = tmp_path / f"scope{index}"
            scope.mkdir()
            with pytest.raises(FileAccessError, match="credentials or secrets"):
                write_file({"path": name, "content": "SECRET=1"}, scope)
            assert list(scope.iterdir()) == []

    def test_a_trailing_space_does_not_hide_a_token_or_a_key(self, tmp_path):
        """The same trick must not work on the other rules.

        The name set, the token set and the suffix set are three separate
        checks, and a trailing space has to defeat none of them.
        """
        for name in ("token.json ", "token.json.", "server.pem ", "server.pem."):
            scope = tmp_path / name.strip().replace(".", "_")
            scope.mkdir()
            with pytest.raises(FileAccessError, match="credentials or secrets"):
                write_file({"path": name, "content": "SECRET=1"}, scope)
            assert list(scope.iterdir()) == []

    def test_a_token_file_is_refused(self, tmp_path):
        """§9 lists token files among the things that are never touched."""
        for name in ("token.json", "tokens.json", "access_tokens.json"):
            with pytest.raises(FileAccessError, match="credentials or secrets"):
                write_file({"path": name, "content": "{}"}, tmp_path)

    def test_an_alternate_data_stream_of_a_secret_is_refused(self, tmp_path):
        """A stream belongs to the file it is attached to.

        On Windows ".env:stream" is another stream of ".env", not a file of
        its own. The name that is judged is the one before the colon, so the
        stream of a sensitive file is refused too.
        """
        secret = tmp_path / ".env"
        secret.write_text("REAL_SECRET=1")
        result = subprocess.run(
            ["cmd", "/c", "echo", "STREAM_SECRET", ">", str(tmp_path / ".env:stream")],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            pytest.skip("alternate data streams are not available here")
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            read_file({"path": ".env:stream"}, tmp_path)
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            write_file({"path": ".env:stream", "content": "PWNED"}, tmp_path)

    def test_an_alternate_data_stream_cannot_escape_the_scope(self, tmp_path):
        """A stream on a hardlinked file would write outside the scope.

        The colon is part of the *name* on Windows, so "notes.txt:hidden"
        resolves as an ordinary file with a strange name — nothing about
        it points at the file the stream really belongs to. Without the
        owner being judged, the write lands on the out-of-scope file the
        hardlink names.
        """
        if os.name != "nt":
            pytest.skip("alternate data streams are a Windows thing")
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        target = outside / "target.txt"
        target.write_text("ORIGINAL")
        link = scope / "notes.txt"
        if not _make_hardlink(link, target):
            pytest.skip("hard links are not available here")

        with pytest.raises(FileAccessError, match="linked to more than one place"):
            write_file({"path": "notes.txt:hidden", "content": "PWNED"}, scope)
        assert not os.path.exists(str(outside / "target.txt:hidden"))
        assert target.read_text() == "ORIGINAL"

    def test_an_alternate_data_stream_cannot_escape_through_a_traversal(self, tmp_path):
        """The same escape, through "..".

        The owner of a stream is resolved by its parent, so a stream
        naming a file outside the scope is refused before anything is
        written.
        """
        if os.name != "nt":
            pytest.skip("alternate data streams are a Windows thing")
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        target = outside / "target.txt"
        target.write_text("ORIGINAL")

        with pytest.raises(FileAccessError, match="outside the directory"):
            write_file({"path": "../outside/target.txt:hidden", "content": "PWNED"}, scope)
        assert not os.path.exists(str(outside / "target.txt:hidden"))
        assert target.read_text() == "ORIGINAL"

    def test_an_alternate_data_stream_cannot_be_read_through_a_traversal(self, tmp_path):
        """The read side of the same escape.

        The owner of a stream is resolved by its parent, so a stream
        naming a file outside the scope is refused before anything is
        read.
        """
        if os.name != "nt":
            pytest.skip("alternate data streams are a Windows thing")
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        target = outside / "target.txt"
        target.write_text("ORIGINAL")
        with open(str(outside / "target.txt:hidden"), "w") as handle:
            handle.write("SECRET")

        with pytest.raises(FileAccessError, match="outside the directory"):
            read_file({"path": "../outside/target.txt:hidden"}, scope)

    def test_an_alternate_data_stream_on_an_ordinary_file_still_works(self, tmp_path):
        """The rule must not refuse a stream that stays inside the scope.

        A stream on a file in the project is the owner's business, not a
        secret and not an escape. Over-refusing here would make the tool
        useless for the one thing a stream is good for.
        """
        if os.name != "nt":
            pytest.skip("alternate data streams are a Windows thing")
        (tmp_path / "notes.txt").write_text("original")
        assert write_file(
            {"path": "notes.txt:hidden", "content": "ok"}, tmp_path
        ).startswith("File created")
        assert read_file({"path": "notes.txt:hidden"}, tmp_path) == "ok"

    def test_a_path_that_starts_with_a_colon_is_refused(self, tmp_path):
        """A name that begins with a colon names no owner at all.

        Windows would read "name:stream" as a stream of "name", but a name
        that *starts* with a colon names nothing — so it is not a stream,
        and there is no owner to judge. It must be refused as an ordinary
        path, not raise a raw ValueError out of the path resolution: a
        raw exception is not a tool error, so the approval prompt would
        collapse to the bare tool name and the owner would approve a write
        without being told what it was.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        for path in (":stream", ":"):
            with pytest.raises(FileAccessError):
                write_file({"path": path, "content": "x"}, scope)
            with pytest.raises(FileAccessError):
                read_file({"path": path}, scope)
        assert list(scope.iterdir()) == []

    def test_the_prompt_names_a_path_that_starts_with_a_colon(self, tmp_path):
        """The prompt must still say what is being written."""
        detail = write_file_tool().target_detail(
            {"path": ":stream", "content": "hello"}, tmp_path
        )
        assert ":stream" in detail
        assert "5 bytes" in detail

    def test_a_null_byte_in_the_path_is_refused(self, tmp_path):
        """A null byte must not reach the file system as a raw error.

        The approval prompt swallows anything it does not recognise, so a
        raw ValueError there would collapse the CRITICAL prompt to the bare
        tool name — the owner would approve a write without being told what
        it was.
        """
        with pytest.raises(FileAccessError, match="null character"):
            write_file({"path": "a\x00b.txt", "content": "x"}, tmp_path)

    def test_empty_path_refused(self, tmp_path):
        with pytest.raises(FileAccessError, match="no file was named"):
            write_file({"path": "", "content": "x"}, tmp_path)

    def test_missing_content_refused(self, tmp_path):
        with pytest.raises(FileAccessError, match="content must be a string"):
            write_file({"path": "x.txt"}, tmp_path)

    def test_no_scope_refused(self):
        with pytest.raises(FileAccessError, match="no directory is set up"):
            write_file({"path": "x.txt", "content": "x"}, None)


class TestListFiles:
    """The new list_files tool — ROUTINE tier."""

    def test_list_root(self, tmp_path):
        (tmp_path / "a.txt").write_text("a")
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "b.txt").write_text("b")
        out = list_files({"path": "."}, tmp_path)
        assert "a.txt" in out
        assert "sub/" in out

    def test_list_subdir(self, tmp_path):
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "b.txt").write_text("b")
        out = list_files({"path": "sub"}, tmp_path)
        assert "b.txt" in out

    def test_sensitive_files_are_not_listed(self, tmp_path):
        """A file CASPER would refuse to read is not listed either."""
        (tmp_path / ".env").write_text("x")
        (tmp_path / "a.txt").write_text("a")
        out = list_files({"path": "."}, tmp_path)
        assert ".env" not in out
        assert "a.txt" in out

    def test_a_sensitive_directory_is_not_listed(self, tmp_path):
        (tmp_path / ".git").mkdir()
        (tmp_path / ".git" / "config").write_text("x")
        out = list_files({"path": "."}, tmp_path)
        assert ".git" not in out

    def test_a_hardlinked_file_is_not_listed(self, tmp_path):
        """The listing and the reader must agree.

        A hardlink names a file that also lives somewhere else, and the
        reader refuses it. Listing it anyway would promise something the
        reader will not do.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "secret.txt"
        outside.write_text("ORIGINAL")
        link = scope / "notes.txt"
        if not _make_hardlink(link, outside):
            pytest.skip("hard links are not available here")
        out = list_files({"path": "."}, scope)
        assert "notes.txt" not in out

    def test_a_link_to_a_directory_outside_the_scope_shows_its_name_only(self, tmp_path):
        """The name of an out-of-scope directory may be listed; its contents may not.

        A junction inside the scope that points out of it is named in the
        listing, because the name itself is inside the scope. Listing
        *through* it is refused, so nothing outside the scope is ever read.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("SECRET")
        link = scope / "link"
        if not _make_junction(link, outside):
            pytest.skip("neither symlinks nor junctions are available here")
        assert "link/" in list_files({"path": "."}, scope)
        with pytest.raises(FileAccessError, match="outside the directory"):
            list_files({"path": "link"}, scope)

    def test_a_link_out_of_the_scope_names_only_the_link(self, tmp_path):
        """A link that points out of the scope leaks nothing of its target.

        The name of the link is inside the scope, so it may be listed. The
        target's name is outside it and must never appear anywhere — not
        in the listing, and not in the refusal.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / ".env").write_text("SECRET=1")
        link = scope / "dirlink"
        if not _make_junction(link, outside):
            pytest.skip("neither symlinks nor junctions are available here")
        out = list_files({"path": "."}, scope)
        assert out == "dirlink/"
        assert ".env" not in out
        with pytest.raises(FileAccessError, match="outside the directory"):
            read_file({"path": "dirlink/.env"}, scope)

    def test_a_link_pointing_at_a_secret_is_not_listed(self, tmp_path):
        """The listing and the reader must agree about a link's target.

        A link with an innocent name that points at a sensitive file is
        refused by the reader, because the *target* is what the reader
        judges. Listing it anyway would teach the model that the secret
        is there and that reading it was refused for secrecy — which is
        exactly the signal that invites a retry under a second name.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        (scope / "secrets").mkdir()
        (scope / "secrets" / "key.pem").write_text("SECRET")
        (scope / "ordinary.txt").write_text("fine")
        link = scope / "notes"
        if not _make_junction(link, scope / "secrets"):
            pytest.skip("neither symlinks nor junctions are available here")
        out = list_files({"path": "."}, scope)
        assert "notes" not in out
        assert "ordinary.txt" in out
        # The reader refuses it, so the listing must not advertise it.
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            read_file({"path": "notes/key.pem"}, scope)

    def test_a_link_pointing_at_a_secret_file_is_not_listed(self, tmp_path):
        """The same rule for a link that points at one sensitive *file*.

        On Windows a junction to a file is a broken directory junction, so
        this shape needs a real symlink and skips without the privilege.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        (scope / ".env").write_text("SECRET=1")
        (scope / "ordinary.txt").write_text("fine")
        link = scope / "notes.txt"
        _symlink_or_skip(link, scope / ".env")
        out = list_files({"path": "."}, scope)
        assert "notes.txt" not in out
        assert "ordinary.txt" in out
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            read_file({"path": "notes.txt"}, scope)

    def test_a_dangling_link_is_not_listed(self, tmp_path):
        """A link that points at nothing is refused by the reader.

        The listing says what may be read, so it does not advertise a file
        that cannot be read.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        link = scope / "notes"
        if not _make_junction(link, scope / "nowhere"):
            pytest.skip("neither symlinks nor junctions are available here")
        out = list_files({"path": "."}, scope)
        assert "notes" not in out

    def test_a_link_named_like_a_secret_is_not_listed(self, tmp_path):
        """The listing judges the entry's *own* name, not only its target.

        A link called "credentials" is refused by the reader, because the
        name is a sensitive one. The listing must refuse it for the same
        reason — a link whose target is innocent does not make its own
        name innocent.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        real = scope / "real"
        real.mkdir()
        (real / "readme.md").write_text("fine")
        link = scope / "credentials"
        if not _make_junction(link, real):
            pytest.skip("neither symlinks nor junctions are available here")
        out = list_files({"path": "."}, scope)
        assert "credentials" not in out
        assert "real/" in out
        with pytest.raises(FileAccessError, match="credentials or secrets"):
            read_file({"path": "credentials/readme.md"}, scope)

    def test_an_out_of_scope_link_to_a_secret_directory_is_still_listed(self, tmp_path):
        """Only the parts of a target inside the scope are judged.

        A link that points out of the scope is named in the listing under
        its own innocent name. Its target's name — even when that name is
        a sensitive one — is outside the scope, so it is not judged and
        not mentioned: refusing to list the link would leak nothing, but
        would also hide a directory the owner can plainly see.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "secrets"
        outside.mkdir()
        (outside / "secret.txt").write_text("SECRET")
        link = scope / "link"
        if not _make_junction(link, outside):
            pytest.skip("neither symlinks nor junctions are available here")
        out = list_files({"path": "."}, scope)
        assert out == "link/"
        assert "secret" not in out
        # And it still cannot be listed through.
        with pytest.raises(FileAccessError, match="outside the directory"):
            list_files({"path": "link"}, scope)

    def test_a_link_pointing_at_a_secret_in_a_subdirectory_is_not_listed(self, tmp_path):
        """The target is judged on every part of its path, not only its name."""
        scope = tmp_path / "project"
        scope.mkdir()
        (scope / "sub").mkdir()
        (scope / "sub" / "secrets").mkdir()
        (scope / "sub" / "secrets" / "key.pem").write_text("SECRET")
        link = scope / "sub" / "notes"
        if not _make_junction(link, scope / "sub" / "secrets"):
            pytest.skip("neither symlinks nor junctions are available here")
        out = list_files({"path": "sub"}, scope)
        assert "notes" not in out

    def test_empty_directory(self, tmp_path):
        out = list_files({"path": "."}, tmp_path)
        assert out == "(empty)"

    def test_not_a_directory(self, tmp_path):
        f = tmp_path / "file.txt"
        f.write_text("x")
        with pytest.raises(FileAccessError, match="not a directory"):
            list_files({"path": "file.txt"}, tmp_path)

    def test_scope_escape(self, tmp_path):
        with pytest.raises(FileAccessError, match="outside the directory"):
            list_files({"path": ".."}, tmp_path)

    def test_a_junction_out_of_the_scope_is_refused(self, tmp_path):
        scope = tmp_path / "project"
        scope.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        link = scope / "link"
        if not _make_junction(link, outside):
            pytest.skip("neither symlinks nor junctions are available here")
        with pytest.raises(FileAccessError, match="outside the directory"):
            list_files({"path": "link"}, scope)

    def test_no_scope_refused(self):
        with pytest.raises(FileAccessError, match="no directory is set up"):
            list_files({"path": "."}, None)


class TestFileAccessErrorInheritance:
    """FileAccessError is a ToolError so the executor marks it recoverable."""

    def test_is_tool_error(self):
        assert issubclass(FileAccessError, ToolError)


class TestTheToolDefinitions:
    """The tiers, the scopes and the schemas the model is shown."""

    def test_write_file_is_critical_and_scoped_to_the_project(self):
        tool = write_file_tool()
        assert tool.tier is PermissionTier.CRITICAL
        assert tool.scope == "project"

    def test_list_files_is_routine_and_scoped_to_the_project(self):
        tool = list_files_tool()
        assert tool.tier is PermissionTier.ROUTINE
        assert tool.scope == "project"

    def test_write_file_needs_a_path_and_content(self):
        problems = write_file_tool().validate({"path": "a.txt"})
        assert any("content" in problem for problem in problems)

    def test_write_file_takes_no_other_arguments(self):
        problems = write_file_tool().validate(
            {"path": "a.txt", "content": "x", "mode": "w"}
        )
        assert problems

    def test_the_prompt_names_the_path_and_the_size(self):
        detail = write_file_tool().target_detail(
            {"path": "notes.txt", "content": "hello"}, None
        )
        assert detail == "write: notes.txt (5 bytes)"

    def test_the_prompt_survives_content_it_cannot_encode(self, tmp_path):
        """A lone surrogate survives the provider's JSON parsing.

        The prompt must still name the path and the size: a prompt that
        falls back to the bare tool name tells the owner nothing about
        what they are approving.
        """
        detail = write_file_tool().target_detail(
            {"path": "notes.txt", "content": "ok\ud800bad"}, tmp_path
        )
        assert "notes.txt" in detail
        assert "bytes" in detail

    def test_the_prompt_names_the_path_the_write_lands_on(self, tmp_path):
        """A link inside the scope may point at a file under another name.

        The owner approves one path, so that is the path the prompt must
        name — not the one that was asked for.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        real = scope / "realdir"
        real.mkdir()
        link = scope / "j"
        if not _make_junction(link, real):
            pytest.skip("neither symlinks nor junctions are available here")
        detail = write_file_tool().target_detail(
            {"path": "j/target.txt", "content": "abc"}, scope
        )
        assert "realdir" in detail
        assert "j" not in detail

    def test_the_prompt_does_not_warn_about_overwriting_a_directory(self, tmp_path):
        """A directory is not a file, and the write will be refused."""
        (tmp_path / "adir").mkdir()
        detail = write_file_tool().target_detail(
            {"path": "adir", "content": "x"}, tmp_path
        )
        assert "this will overwrite an existing file" not in detail

    def test_the_prompt_says_when_the_target_holds_credentials(self, tmp_path):
        """The owner must not be asked to approve a write to a secret blindly.

        The write will be refused, but the prompt is where the owner sees
        what they are approving — so it says that the target holds
        credentials rather than naming a path and nothing else.
        """
        detail = write_file_tool().target_detail(
            {"path": ".env", "content": "SECRET=1"}, tmp_path
        )
        assert "credentials" in detail

    def test_the_prompt_says_when_the_target_holds_credentials_by_another_name(self, tmp_path):
        """A link whose own name is innocent is judged by what it points at."""
        scope = tmp_path / "project"
        scope.mkdir()
        (scope / "secrets").mkdir()
        (scope / "secrets" / "key.pem").write_text("SECRET")
        link = scope / "notes"
        if not _make_junction(link, scope / "secrets"):
            pytest.skip("neither symlinks nor junctions are available here")
        detail = write_file_tool().target_detail(
            {"path": "notes/key.pem", "content": "x"}, scope
        )
        assert "credentials" in detail

    def test_the_prompt_warns_about_an_overwrite(self):
        """The owner must know the write will replace what is there."""
        scope = Path(str(Path.cwd()))
        existing = Path.cwd() / "README.md"
        if not existing.exists():
            pytest.skip("no file to overwrite in the working directory")
        detail = write_file_tool().target_detail(
            {"path": existing.name, "content": "x"}, scope
        )
        assert "this will overwrite an existing file" in detail
        assert existing.name in detail

    def test_the_list_announcement_names_the_directory(self):
        detail = list_files_tool().target_detail({"path": "casper/tools"}, None)
        assert detail == "list: casper/tools"


class TestTheApprovalGate:
    """`write_file` is CRITICAL: the owner approves every write."""

    async def test_a_write_asks_and_names_the_exact_path(self):
        asked: list[tuple[str, PermissionTier, str]] = []

        class Yes:
            async def ask(self, tool, tier, detail):
                asked.append((tool, tier, detail))
                return True

        gate = PermissionGate(Yes())
        decision = await gate.check(
            call("write_file", {"path": "notes.txt", "content": "hello"}),
            write_file_tool(),
            detail="write: notes.txt (5 bytes)",
        )
        assert decision.decision is Decision.APPROVED
        assert asked[0][0] == "write_file"
        assert asked[0][2] == "write: notes.txt (5 bytes)"

    async def test_a_denied_write_never_runs(self):
        class No:
            async def ask(self, tool, tier, detail):
                return False

        gate = PermissionGate(No())
        decision = await gate.check(
            call("write_file", {"path": "notes.txt", "content": "hello"}),
            write_file_tool(),
        )
        assert decision.decision is Decision.DENIED
        assert not decision.allowed

    async def test_a_stored_preference_never_approves_a_write(self):
        """A "yes" remembered from before must not approve a critical write."""
        asked: list[str] = []

        class Yes:
            async def ask(self, tool, tier, detail):
                asked.append(detail)
                return True

        gate = PermissionGate(Yes())
        gate.set_preference("write_file", True)
        await gate.check(
            call("write_file", {"path": "notes.txt", "content": "hello"}),
            write_file_tool(),
        )
        assert asked, "the critical tier must still ask"

    async def test_a_stored_no_never_approves_a_write(self):
        asked: list[str] = []

        class Yes:
            async def ask(self, tool, tier, detail):
                asked.append(detail)
                return True

        gate = PermissionGate(Yes())
        gate.set_preference("write_file", False)
        await gate.check(
            call("write_file", {"path": "notes.txt", "content": "hello"}),
            write_file_tool(),
        )
        assert asked, "the critical tier must always ask"

    async def test_a_list_is_auto_approved(self):
        class Yes:
            async def ask(self, tool, tier, detail):
                raise AssertionError("a routine tool must not ask")

        gate = PermissionGate(Yes())
        decision = await gate.check(
            call("list_files", {"path": "."}), list_files_tool()
        )
        assert decision.decision is Decision.AUTO
        assert decision.allowed


class TestTheAuditTrail:
    """Every decision is recorded, with the payload masked."""

    async def test_a_write_is_recorded_with_its_path(self):
        audit = AuditLog()
        gate = PermissionGate(audit=audit)
        await gate.check(
            call("write_file", {"path": "notes.txt", "content": "hello"}),
            write_file_tool(),
        )
        assert len(audit.entries) == 1
        entry = audit.entries[0]
        assert entry.tool == "write_file"
        assert entry.tier is PermissionTier.CRITICAL
        assert entry.arguments["path"] == "notes.txt"

    async def test_the_written_content_is_not_in_the_audit_log(self):
        """The content is the file itself; the log keeps the path."""
        audit = AuditLog()
        gate = PermissionGate(audit=audit)
        await gate.check(
            call("write_file", {"path": "notes.txt", "content": "SUPER-SECRET"}),
            write_file_tool(),
        )
        recorded = json.dumps(audit.entries[0].to_dict(), default=str)
        assert "SUPER-SECRET" not in recorded
        assert MASK in recorded

    async def test_the_decision_itself_holds_no_content(self):
        """The in-memory decision is kept by the run history.

        The audit log redacts on the way out, but the decision object
        itself must never hold a payload.
        """
        gate = PermissionGate()
        decision = await gate.check(
            call("write_file", {"path": "notes.txt", "content": "SUPER-SECRET"}),
            write_file_tool(),
        )
        assert decision.arguments["content"] == MASK
        assert "SUPER-SECRET" not in json.dumps(decision.arguments, default=str)

    async def test_the_audit_log_on_disk_holds_no_content(self, tmp_path):
        path = tmp_path / "audit.jsonl"
        audit = AuditLog(path=path)
        gate = PermissionGate(audit=audit)
        await gate.check(
            call("write_file", {"path": "notes.txt", "content": "SUPER-SECRET"}),
            write_file_tool(),
        )
        assert "SUPER-SECRET" not in path.read_text(encoding="utf-8")

    async def test_a_list_is_recorded_too(self):
        audit = AuditLog()
        gate = PermissionGate(audit=audit)
        await gate.check(call("list_files", {"path": "."}), list_files_tool())
        assert len(audit.entries) == 1
        assert audit.entries[0].tool == "list_files"
        assert audit.entries[0].decision is Decision.AUTO

    async def test_the_timestamp_is_iso_formatted(self, tmp_path):
        """The log line carries an ISO timestamp, so it can be sorted.

        Nothing else in the suite looks at the timestamp, so a regression
        that wrote a different format would pass every other test.
        """
        path = tmp_path / "audit.jsonl"
        audit = AuditLog(path=path)
        gate = PermissionGate(audit=audit)
        await gate.check(
            call("write_file", {"path": "notes.txt", "content": "hello"}),
            write_file_tool(),
        )
        line = json.loads(path.read_text(encoding="utf-8").strip())
        assert datetime.fromisoformat(line["timestamp"]).tzinfo is not None


class TestIntegrationWithExecutor:
    """These use the real executor path with a mock gate."""

    async def test_write_file_via_executor(self, tmp_path):
        registry = ToolRegistry()
        registry.register(write_file_tool())
        executor = ToolExecutor(registry, scopes={"project": tmp_path})

        result = await executor.execute_async(
            call("write_file", {"path": "exec.txt", "content": "via executor"})
        )
        assert result.success
        assert "created" in result.output
        assert (tmp_path / "exec.txt").read_text() == "via executor"

    async def test_list_files_via_executor(self, tmp_path):
        (tmp_path / "a.txt").write_text("a")
        registry = ToolRegistry()
        registry.register(list_files_tool())
        executor = ToolExecutor(registry, scopes={"project": tmp_path})

        result = await executor.execute_async(call("list_files", {"path": "."}))
        assert result.success
        assert "a.txt" in result.output

    async def test_a_refused_path_is_recoverable(self, tmp_path):
        registry = ToolRegistry()
        registry.register(write_file_tool())
        executor = ToolExecutor(registry, scopes={"project": tmp_path})

        result = await executor.execute_async(
            call("write_file", {"path": "../escape.txt", "content": "x"})
        )
        assert not result.success
        assert result.recoverable
        assert "outside" in (result.error or "")

    async def test_a_tool_without_a_scope_cannot_run(self, tmp_path):
        registry = ToolRegistry()
        registry.register(write_file_tool())
        executor = ToolExecutor(registry, scopes={})

        result = await executor.execute_async(
            call("write_file", {"path": "a.txt", "content": "x"})
        )
        assert not result.success
        assert "scope" in (result.error or "")


class ScriptedProvider:
    """A provider that replays a scripted list of event batches."""

    def __init__(self, script: list[list[ProviderEvent]]) -> None:
        self.script = list(script)
        self.calls = 0
        self.seen: list[list] = []

    async def complete_events(self, messages, *, model=None, tools=()):
        self.seen.append(list(messages))
        self.calls += 1
        for event in self.script[self.calls - 1]:
            yield event


def _text(value: str) -> ProviderEvent:
    return ProviderEvent(kind=EventKind.TEXT, text=value)


def _tool_call(name: str, arguments: dict) -> ProviderEvent:
    return ProviderEvent(
        kind=EventKind.TOOL_CALL,
        tool_call=ToolCallRequest(call_id="c1", name=name, arguments=arguments),
    )


def _build(script, *, tools: ToolRegistry, gate, scope: Path, said=None):
    """A ready orchestrator, with the project scope set up."""
    from casper.orchestration.orchestrator import Orchestrator

    provider = ScriptedProvider(script)
    orchestrator = Orchestrator(
        provider=provider,
        tools=tools,
        gate=gate,
        executor=ToolExecutor(tools, scopes={"project": scope}),
        announce=None if said is None else said.append,
    )
    return orchestrator, provider


class TestTheWholePath:
    """The orchestrator, the gate and the executor, together."""

    async def test_an_approved_write_happens_and_is_audited(self, tmp_path):
        asked: list[str] = []

        class Yes:
            async def ask(self, tool, tier, detail):
                asked.append(detail)
                return True

        audit = AuditLog()
        registry = ToolRegistry()
        registry.register(write_file_tool())
        orchestrator, _ = _build(
            [
                [_tool_call("write_file", {"path": "a.txt", "content": "hi"}), _text("ok")],
                [_text("done")],
            ],
            tools=registry,
            gate=PermissionGate(Yes(), audit=audit),
            scope=tmp_path,
        )
        result = await orchestrator.run(
            AgentDefinition(name="developer", tools=("write_file",)), "write a.txt"
        )
        assert (tmp_path / "a.txt").read_text() == "hi"
        assert asked, "the owner must be asked before a write"
        assert audit.entries[0].decision is Decision.APPROVED

    async def test_the_prompt_warns_that_the_file_exists(self, tmp_path):
        asked: list[str] = []
        (tmp_path / "a.txt").write_text("old", encoding="utf-8")

        class Yes:
            async def ask(self, tool, tier, detail):
                asked.append(detail)
                return True

        registry = ToolRegistry()
        registry.register(write_file_tool())
        orchestrator, _ = _build(
            [
                [_tool_call("write_file", {"path": "a.txt", "content": "new"}), _text("ok")],
                [_text("done")],
            ],
            tools=registry,
            gate=PermissionGate(Yes()),
            scope=tmp_path,
        )
        await orchestrator.run(
            AgentDefinition(name="developer", tools=("write_file",)), "rewrite a.txt"
        )
        assert "this will overwrite an existing file" in asked[0]
        assert "a.txt" in asked[0]

    async def test_a_denied_write_never_touches_the_file(self, tmp_path):
        class No:
            async def ask(self, tool, tier, detail):
                return False

        registry = ToolRegistry()
        registry.register(write_file_tool())
        orchestrator, _ = _build(
            [
                [_tool_call("write_file", {"path": "a.txt", "content": "new"}), _text("ok")],
                [_text("done")],
            ],
            tools=registry,
            gate=PermissionGate(No()),
            scope=tmp_path,
        )
        result = await orchestrator.run(
            AgentDefinition(name="developer", tools=("write_file",)), "write a.txt"
        )
        assert not (tmp_path / "a.txt").exists()
        assert "permission denied" in result.messages[0].content

    async def test_the_content_stays_out_of_the_transcript(self, tmp_path):
        """The transcript is plaintext at rest — a second copy is a risk."""
        registry = ToolRegistry()
        registry.register(write_file_tool())
        orchestrator, _ = _build(
            [
                [
                    _tool_call("write_file", {"path": "a.txt", "content": "SUPER-SECRET"}),
                    _text("ok"),
                ],
                [_text("done")],
            ],
            tools=registry,
            gate=PermissionGate(_Yes()),
            scope=tmp_path,
        )
        result = await orchestrator.run(
            AgentDefinition(name="developer", tools=("write_file",)), "write a.txt"
        )
        assert "SUPER-SECRET" not in result.messages[0].content

    async def test_the_content_stays_out_of_the_run_history(self, tmp_path):
        registry = ToolRegistry()
        registry.register(write_file_tool())
        orchestrator, _ = _build(
            [
                [
                    _tool_call("write_file", {"path": "a.txt", "content": "SUPER-SECRET"}),
                    _text("ok"),
                ],
                [_text("done")],
            ],
            tools=registry,
            gate=PermissionGate(_Yes()),
            scope=tmp_path,
        )
        result = await orchestrator.run(
            AgentDefinition(name="developer", tools=("write_file",)), "write a.txt"
        )
        recorded = json.dumps(result.history.tool_calls[0].arguments, default=str)
        assert "SUPER-SECRET" not in recorded

    async def test_a_list_is_announced_and_runs(self, tmp_path):
        said: list[str] = []
        (tmp_path / "a.txt").write_text("a", encoding="utf-8")
        registry = ToolRegistry()
        registry.register(list_files_tool())
        orchestrator, _ = _build(
            [
                [_tool_call("list_files", {"path": "."}), _text("ok")],
                [_text("done")],
            ],
            tools=registry,
            gate=PermissionGate(),
            scope=tmp_path,
            said=said,
        )
        await orchestrator.run(
            AgentDefinition(name="developer", tools=("list_files",)), "list the files"
        )
        assert len(orchestrator.history) >= 1

    async def test_the_list_announcement_names_the_directory(self, tmp_path):
        """A routine call runs without asking, so the announcement is the
        only place its target is named."""
        said: list[str] = []
        (tmp_path / "sub").mkdir()
        registry = ToolRegistry()
        registry.register(list_files_tool())
        orchestrator, _ = _build(
            [
                [_tool_call("list_files", {"path": "sub"}), _text("ok")],
                [_text("done")],
            ],
            tools=registry,
            gate=PermissionGate(),
            scope=tmp_path,
            said=said,
        )
        await orchestrator.run(
            AgentDefinition(name="developer", tools=("list_files",)), "list the files"
        )
        assert any("list: sub" in line for line in said), said


class _Yes:
    """An approval prompt that says yes."""

    async def ask(self, tool, tier, detail):
        return True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
