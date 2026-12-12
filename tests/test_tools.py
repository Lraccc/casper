"""The tool subsystem: definitions, the registry, the executor, the file tool.

The tests that matter here are the negative ones: a malformed schema must
fail loudly, an unregistered tool must never run, a path outside the scope
must never be read, and a sensitive file must never be read whatever the
path looks like.

**One test needs a privilege on Windows.**
`test_a_symlink_out_of_the_scope_is_refused` creates a real symbolic link,
which Windows refuses with `WinError 1314` unless the process holds
`SeCreateSymbolicLinkPrivilege`. To run it, either:

* start an **elevated** shell (Run as administrator) and run pytest from
  there; or
* turn on **Developer Mode** (Settings > Update & Security > For
  developers > Developer Mode) and re-run.

Without either, that one test skips and says why. The escape it covers is
still tested on every host by `test_a_junction_out_of_the_scope_is_refused`,
which uses a directory junction and needs no privilege at all.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from casper.core.errors import ConfigError
from casper.core.models import PermissionTier, ToolCall
from casper.tools.definition import ToolDefinition
from casper.tools.executor import ToolExecutor
from casper.tools.files import (
    MAX_FILE_BYTES,
    FileAccessError,
    is_sensitive_path,
    read_file,
    read_file_tool,
    resolve_in_scope,
)
from casper.tools.registry import ToolRegistry


def call(name: str, arguments: dict | None = None, agent: str = "general") -> ToolCall:
    """A tool call, as the orchestrator would build it."""
    return ToolCall(
        call_id="call_1",
        name=name,
        arguments=arguments or {},
        agent=agent,
    )


def _make_junction(link: Path, target: Path) -> bool:
    """Point a directory junction at `target`. False if it cannot be made."""
    import subprocess

    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def _symlink_privilege_error() -> OSError | None:
    """The error Windows gives when symlinks cannot be created, or `None`.

    Windows refuses `os.symlink` with `WinError 1314` unless the process
    holds the SeCreateSymbolicLinkPrivilege privilege. That comes from an
    elevated shell, or from Developer Mode being on
    (Settings > Update & Security > For developers > Developer Mode).
    """
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "target.txt"
        target.write_text("x", encoding="utf-8")
        try:
            os.symlink(target, Path(tmp) / "link.txt")
        except OSError as exc:
            return exc
    return None


class TestDefinition:
    def test_a_tool_needs_a_name(self):
        with pytest.raises(ConfigError):
            ToolDefinition(name="  ")

    def test_the_name_must_be_usable(self):
        with pytest.raises(ConfigError):
            ToolDefinition(name="read file")

    def test_a_malformed_schema_fails_at_construction(self):
        """A broken schema must be a loud failure, not a runtime surprise."""
        with pytest.raises(ConfigError):
            ToolDefinition(name="t", parameters={"type": "not-a-type"})

    def test_a_schema_that_is_not_an_object_is_refused(self):
        with pytest.raises(ConfigError):
            ToolDefinition(name="t", parameters={"type": "string"})

    def test_an_unknown_schema_key_is_refused(self):
        with pytest.raises(ConfigError):
            ToolDefinition(name="t", parameters={"type": "object", "propertiez": {}})

    def test_a_required_key_must_be_described(self):
        with pytest.raises(ConfigError):
            ToolDefinition(
                name="t",
                parameters={"type": "object", "required": ["path"], "properties": {}},
            )

    def test_an_unserialisable_schema_is_refused(self):
        with pytest.raises(ConfigError):
            ToolDefinition(name="t", parameters={"type": "object", "description": object()})

    def test_a_missing_required_argument_is_reported(self):
        tool = ToolDefinition(
            name="t",
            parameters={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        )
        assert tool.validate({}) == ["the argument 'path' is required"]

    def test_a_wrong_type_is_reported(self):
        tool = ToolDefinition(
            name="t",
            parameters={
                "type": "object",
                "properties": {"count": {"type": "integer"}},
            },
        )
        assert tool.validate({"count": "three"}) == [
            "the argument 'count' must be integer, not str"
        ]

    def test_a_boolean_is_not_a_number(self):
        tool = ToolDefinition(
            name="t",
            parameters={"type": "object", "properties": {"n": {"type": "number"}}},
        )
        assert tool.validate({"n": True}) == ["the argument 'n' must be a number"]

    def test_an_unexpected_argument_is_reported(self):
        tool = ToolDefinition(
            name="t",
            parameters={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "additionalProperties": False,
            },
        )
        assert tool.validate({"other": 1}) == [
            "the argument 'other' is not accepted by t"
        ]

    def test_valid_arguments_have_no_problems(self):
        tool = ToolDefinition(
            name="t",
            parameters={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        )
        assert tool.validate({"path": "a.py"}) == []

    def test_the_schema_is_what_the_model_sees(self):
        tool = ToolDefinition(name="t", description="does a thing")
        assert tool.schema.name == "t"
        assert tool.schema.description == "does a thing"
        assert tool.schema.to_wire()["function"]["name"] == "t"


class TestRegistry:
    def test_a_tool_is_found_by_name(self):
        registry = ToolRegistry()
        registry.register(ToolDefinition(name="read_file"))
        assert registry.get("read_file") is not None
        assert registry.get("nope") is None

    def test_an_unknown_tool_is_a_clear_failure(self):
        with pytest.raises(ConfigError):
            ToolRegistry().require("nope")

    def test_tools_are_listed_by_risk_class(self):
        registry = ToolRegistry()
        registry.register(ToolDefinition(name="safe_one", tier=PermissionTier.SAFE))
        registry.register(ToolDefinition(name="risky", tier=PermissionTier.SENSITIVE))
        assert [t.name for t in registry.for_tier(PermissionTier.SENSITIVE)] == ["risky"]

    def test_the_schemas_are_narrowed_by_name(self):
        registry = ToolRegistry()
        registry.register(ToolDefinition(name="one"))
        registry.register(ToolDefinition(name="two"))
        assert [s.name for s in registry.schemas(["one"])] == ["one"]

    def test_every_tool_is_offered_when_no_allowlist_is_given(self):
        registry = ToolRegistry()
        registry.register(ToolDefinition(name="one"))
        registry.register(ToolDefinition(name="two"))
        assert [s.name for s in registry.schemas()] == ["one", "two"]


class TestExecutor:
    def _registry(self):
        registry = ToolRegistry()
        registry.register(
            ToolDefinition(
                name="echo",
                parameters={
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
                handler=lambda arguments, scope: arguments["text"],
            )
        )
        return registry

    def test_a_tool_runs_and_returns_its_output(self):
        executor = ToolExecutor(self._registry())
        result = executor.execute(call("echo", {"text": "hello"}))
        assert result.success
        assert result.output == "hello"

    def test_an_unregistered_tool_never_runs(self):
        """Defence in depth: the executor refuses what the registry lacks."""
        executor = ToolExecutor(self._registry())
        result = executor.execute(call("nope"))
        assert not result.success
        assert "no tool called" in result.error

    def test_bad_arguments_are_reported_to_the_model(self):
        executor = ToolExecutor(self._registry())
        result = executor.execute(call("echo", {}))
        assert not result.success
        assert result.recoverable
        assert "required" in result.error

    def test_a_tool_that_raises_becomes_a_result_not_a_crash(self):
        def boom(arguments, scope):
            raise RuntimeError("no")

        registry = ToolRegistry()
        registry.register(ToolDefinition(name="boom", handler=boom))
        result = ToolExecutor(registry).execute(call("boom"))
        assert not result.success
        assert "no" in result.error

    def test_an_unresolved_scope_stops_the_tool(self):
        registry = ToolRegistry()
        registry.register(
            ToolDefinition(
                name="scoped",
                scope="project",
                handler=lambda arguments, scope: "ran",
            )
        )
        result = ToolExecutor(registry).execute(call("scoped"))
        assert not result.success
        assert "not set up" in result.error

    def test_the_scope_is_handed_to_the_tool(self):
        registry = ToolRegistry()
        seen: list[Path | None] = []
        registry.register(
            ToolDefinition(
                name="scoped",
                scope="project",
                handler=lambda arguments, scope: seen.append(scope) or "ran",
            )
        )
        executor = ToolExecutor(registry, scopes={"project": Path("/tmp/project")})
        result = executor.execute(call("scoped"))
        assert result.success
        assert seen[0] == Path("/tmp/project").resolve()

    def test_a_huge_output_is_truncated(self):
        registry = ToolRegistry()
        registry.register(
            ToolDefinition(name="big", handler=lambda a, s: "x" * 100)
        )
        executor = ToolExecutor(registry, max_output_chars=10)
        result = executor.execute(call("big"))
        assert "truncated" in result.output
        assert len(result.output) < 100


class TestFileProtection:
    """The protection rules the owner required for the file tool."""

    def test_a_file_inside_the_scope_is_read(self, tmp_path):
        (tmp_path / "a.py").write_text("print('hi')", encoding="utf-8")
        assert read_file({"path": "a.py"}, tmp_path) == "print('hi')"

    def test_a_path_outside_the_scope_is_refused(self, tmp_path):
        outside = tmp_path.parent / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        with pytest.raises(FileAccessError, match="outside"):
            read_file({"path": str(outside)}, tmp_path)

    def test_a_traversal_is_refused(self, tmp_path):
        scope = tmp_path / "project"
        scope.mkdir()
        (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
        with pytest.raises(FileAccessError, match="outside"):
            read_file({"path": "../secret.txt"}, scope)

    def test_a_symlink_out_of_the_scope_is_refused(self, tmp_path):
        """The check is on the resolved path, so a symlink cannot escape.

        Windows needs the SeCreateSymbolicLinkPrivilege privilege for this,
        which means an elevated shell or Developer Mode. Without it the test
        skips and says why; the junction test below covers the same escape
        without any privilege at all.
        """
        scope = tmp_path / "project"
        scope.mkdir()
        target = tmp_path / "secret.txt"
        target.write_text("secret", encoding="utf-8")
        link = scope / "link.txt"
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError) as exc:
            pytest.skip(
                "symlinks need SeCreateSymbolicLinkPrivilege on Windows "
                "(run elevated, or turn on Developer Mode): "
                f"{exc}"
            )
        with pytest.raises(FileAccessError, match="outside"):
            read_file({"path": "link.txt"}, scope)

    def test_the_symlink_privilege_is_documented(self):
        """The symlink test needs a privilege; this says which one.

        The test is a skip, not a pass, when the privilege is missing — so
        this asserts that the reason a caller would be given names the
        privilege and the way to get it.
        """
        error = _symlink_privilege_error()
        if error is None:
            pytest.skip("this host can create symlinks; the check is moot")
        # The Windows error code is 1314; `errno` is the generic EINVAL.
        assert error.winerror == 1314, error
        assert "privilege" in str(error).lower()

    def test_a_junction_out_of_the_scope_is_refused(self, tmp_path):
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
        with pytest.raises(FileAccessError, match="outside"):
            read_file({"path": "link/secret.txt"}, scope)

    def test_a_dotenv_is_refused(self, tmp_path):
        (tmp_path / ".env").write_text("SECRET=1", encoding="utf-8")
        with pytest.raises(FileAccessError, match="credentials"):
            read_file({"path": ".env"}, tmp_path)

    def test_a_private_key_is_refused(self, tmp_path):
        (tmp_path / "server.pem").write_text("-----BEGIN PRIVATE KEY-----", encoding="utf-8")
        with pytest.raises(FileAccessError, match="credentials"):
            read_file({"path": "server.pem"}, tmp_path)

    def test_a_credentials_file_is_refused(self, tmp_path):
        (tmp_path / "credentials.json").write_text("{}", encoding="utf-8")
        with pytest.raises(FileAccessError, match="credentials"):
            read_file({"path": "credentials.json"}, tmp_path)

    def test_a_file_in_a_ssh_directory_is_refused(self, tmp_path):
        ssh = tmp_path / ".ssh"
        ssh.mkdir()
        (ssh / "config").write_text("host x", encoding="utf-8")
        with pytest.raises(FileAccessError, match="credentials"):
            read_file({"path": ".ssh/config"}, tmp_path)

    def test_a_missing_file_is_refused(self, tmp_path):
        with pytest.raises(FileAccessError):
            read_file({"path": "nope.py"}, tmp_path)

    def test_a_too_large_file_is_refused(self, tmp_path):
        (tmp_path / "big.txt").write_text("x" * (MAX_FILE_BYTES + 1), encoding="utf-8")
        with pytest.raises(FileAccessError, match="over the"):
            read_file({"path": "big.txt"}, tmp_path)

    def test_a_directory_is_refused(self, tmp_path):
        (tmp_path / "sub").mkdir()
        with pytest.raises(FileAccessError, match="not a file"):
            read_file({"path": "sub"}, tmp_path)

    def test_a_line_range_is_honoured(self, tmp_path):
        (tmp_path / "a.py").write_text("1\n2\n3\n4\n5", encoding="utf-8")
        assert read_file({"path": "a.py", "start_line": 2, "lines": 2}, tmp_path) == "2\n3"

    def test_sensitive_names_are_recognised(self):
        assert is_sensitive_path(Path("a/.env"))
        assert is_sensitive_path(Path("a/key.pem"))
        assert is_sensitive_path(Path("a/.ssh/config"))
        assert not is_sensitive_path(Path("a/cli.py"))

    def test_the_scope_is_the_whole_project_directory(self, tmp_path):
        target = tmp_path / "a" / "b.py"
        target.parent.mkdir()
        target.write_text("x", encoding="utf-8")
        resolved = resolve_in_scope(tmp_path, "a/b.py")
        assert resolved == target.resolve()


class TestReadFileTool:
    def test_the_tool_is_safe_tier(self):
        assert read_file_tool().tier is PermissionTier.SAFE

    def test_the_tool_is_scoped_to_the_project(self):
        assert read_file_tool().scope == "project"

    def test_the_tool_takes_a_path(self):
        tool = read_file_tool()
        assert tool.validate({"path": "a.py"}) == []
        assert tool.validate({}) == ["the argument 'path' is required"]
