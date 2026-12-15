"""The CLI's agent and tool surface: the commands and the approval prompt.

These tests are the owner's side of Milestone 7: what `/agents` and `/tools`
show, and what happens when a tool needs an answer from the terminal.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from casper import cli
from casper.agents.bundles import write_bundles
from casper.agents.registry import AgentRegistry, load_agents
from casper.cli import _agents_command, _build_agents, _build_tools, _tools_command
from casper.cli import _ConsoleApprovalPrompt
from casper.core.config import SystemConfig
from casper.core.models import PermissionTier
from casper.tools.files import read_file_tool
from casper.tools.registry import ToolRegistry


class TestTheAgentsCommand:
    def test_it_lists_every_agent(self):
        registry = AgentRegistry()
        from casper.agents.bundles import builtin_agents

        for agent in builtin_agents():
            registry.register(agent)
        output = _agents_command(registry)
        for name in ("general", "research", "developer", "system"):
            assert name in output

    def test_it_shows_the_tools_each_agent_may_call(self):
        registry = AgentRegistry()
        from casper.agents.bundles import builtin_agents

        for agent in builtin_agents():
            registry.register(agent)
        output = _agents_command(registry)
        assert "read_file" in output

    def test_every_built_in_agent_has_at_least_one_tool(self):
        """Every built-in bundle now holds a tool, so none says "(none yet)"."""
        registry = AgentRegistry()
        from casper.agents.bundles import builtin_agents

        for agent in builtin_agents():
            registry.register(agent)
        output = _agents_command(registry)
        assert "(none yet)" not in output
        for agent in builtin_agents():
            assert agent.tools, agent.name

    def test_an_agent_with_no_tools_says_so(self):
        """The fallback still fires for a hand-written agent with no tools.

        No built-in bundle is empty any more, so the branch is covered by
        an agent the owner wrote by hand.
        """
        from casper.agents.definition import AgentDefinition

        registry = AgentRegistry()
        registry.register(
            AgentDefinition(
                name="hand-written",
                description="an agent with an empty allowlist",
                tools=(),
            )
        )
        output = _agents_command(registry)
        assert "(none yet)" in output
        assert "hand-written" in output

    def test_an_empty_registry_says_so(self):
        assert "No agents" in _agents_command(AgentRegistry())

    def test_no_registry_says_so(self):
        assert "not available" in _agents_command(None)

    def test_the_agents_command_is_in_the_help(self):
        from casper.cli import HELP

        assert "/agents" in HELP
        assert "/tools" in HELP


class TestTheToolsCommand:
    def test_it_lists_the_registered_tools(self):
        registry = ToolRegistry()
        registry.register(read_file_tool())
        output = _tools_command(registry)
        assert "read_file" in output

    def test_it_shows_the_risk_class(self):
        registry = ToolRegistry()
        registry.register(read_file_tool())
        assert "safe" in _tools_command(registry)

    def test_an_empty_registry_says_so(self):
        assert "No tools" in _tools_command(ToolRegistry())

    def test_no_registry_says_so(self):
        assert "not available" in _tools_command(None)


class TestBuildingTheRegistries:
    def test_the_built_in_agents_are_written_to_the_data_directory(self, tmp_path):
        registry = _build_agents(tmp_path)
        assert set(registry.names()) == {
            "general",
            "research",
            "developer",
            "system",
        }
        assert (tmp_path / "agents" / "general.json").exists()

    def test_a_second_run_does_not_overwrite_an_edited_bundle(self, tmp_path):
        _build_agents(tmp_path)
        path = tmp_path / "agents" / "general.json"
        path.write_text('{"name": "mine"}', encoding="utf-8")
        registry = _build_agents(tmp_path)
        assert path.read_text(encoding="utf-8") == '{"name": "mine"}'
        assert registry.get("mine") is not None
        assert registry.get("general") is None

    def test_a_bundle_the_owner_changed_is_never_upgraded(self, tmp_path):
        """The upgrade only reaches a file that is still exactly ours.

        An owner who added a tool of their own has a file we did not ship,
        so bringing it up to date would take their change away.
        """
        from casper.agents.bundles import _PREVIOUS_BUNDLES

        directory = tmp_path / "agents"
        directory.mkdir(parents=True)
        edited = json.loads(json.dumps(_PREVIOUS_BUNDLES["developer.json"]))
        edited["tools"] = ["read_file", "my_tool"]
        path = directory / "developer.json"
        path.write_text(json.dumps(edited, indent=2) + "\n", encoding="utf-8")

        _build_agents(tmp_path)
        assert json.loads(path.read_text(encoding="utf-8"))["tools"] == [
            "read_file",
            "my_tool",
        ]

    def test_an_unchanged_bundle_is_brought_up_to_date(self, tmp_path):
        """An installation that ran before a tool arrived must gain it.

        A bundle that is still exactly as CASPER last shipped it is ours,
        not the owner's, so it is rewritten. Only a changed file is theirs.
        """
        from casper.agents.bundles import _PREVIOUS_BUNDLES

        directory = tmp_path / "agents"
        directory.mkdir(parents=True)
        (directory / "developer.json").write_text(
            json.dumps(_PREVIOUS_BUNDLES["developer.json"], indent=2) + "\n",
            encoding="utf-8",
        )
        registry = _build_agents(tmp_path)
        developer = registry.require("developer")
        assert "write_file" in developer.tools
        assert "list_files" in developer.tools

    def test_the_tools_are_registered(self):
        registry = _build_tools(SystemConfig())
        assert registry.names() == (
            "read_file",
            "list_files",
            "write_file",
            "process_list",
            "system_info",
            "web_fetch",
        )

    def test_the_search_tool_sits_between_the_system_tools_and_the_fetch(self):
        """Criterion 30: the order is stable whichever way search is set up."""
        registry = _build_tools(SystemConfig(search_provider="tavily"))
        assert registry.names() == (
            "read_file",
            "list_files",
            "write_file",
            "process_list",
            "system_info",
            "web_search",
            "web_fetch",
        )

    def test_the_file_tools_are_scoped_to_the_project(self):
        registry = _build_tools(SystemConfig())
        assert registry.require("list_files").scope == "project"
        assert registry.require("write_file").scope == "project"

    def test_the_developer_agent_may_read_write_and_list(self):
        registry = _build_agents(Path(tempfile.mkdtemp()))
        developer = registry.require("developer")
        assert "read_file" in developer.tools
        assert "write_file" in developer.tools
        assert "list_files" in developer.tools

    def test_the_read_file_tool_is_scoped_to_the_project(self):
        registry = _build_tools(SystemConfig())
        assert registry.require("read_file").scope == "project"

    def test_the_search_tool_is_registered_when_a_provider_is_configured(self):
        config = SystemConfig(search_provider="tavily")
        registry = _build_tools(config)
        assert "web_search" in registry.names()

    def test_no_search_tool_without_a_configured_provider(self):
        """No search backend configured means no search tool."""
        registry = _build_tools(SystemConfig())
        assert "web_search" not in registry.names()

    def test_an_unknown_search_provider_is_refused(self):
        """A misconfigured backend must not break the startup."""
        registry = _build_tools(SystemConfig(search_provider="nope"))
        assert "web_search" not in registry.names()

    def test_a_foreign_search_endpoint_is_refused(self, capsys):
        """The endpoint may only ever name Tavily's own `/search`."""
        registry = _build_tools(
            SystemConfig(
                search_provider="tavily",
                search_base_url="http://169.254.169.254/latest/meta-data",
            )
        )
        assert "web_search" not in registry.names()
        assert "search backend is not usable" in capsys.readouterr().err

    def test_the_configured_tavily_endpoint_is_accepted(self):
        """Naming Tavily's own endpoint is what the setting is for."""
        registry = _build_tools(
            SystemConfig(
                search_provider="tavily",
                search_base_url="https://api.tavily.com/search",
            )
        )
        assert "web_search" in registry.names()

    def test_the_search_tool_is_sensitive_and_scoped_to_the_network(self):
        registry = _build_tools(SystemConfig(search_provider="tavily"))
        tool = registry.require("web_search")
        assert tool.tier is PermissionTier.SENSITIVE
        assert tool.scope == "network"

    async def test_the_search_tool_names_the_exact_query_and_its_cost(self):
        """The owner is asked what will be searched, and what it costs."""
        registry = _build_tools(SystemConfig(search_provider="tavily"))
        tool = registry.require("web_search")
        assert tool.target_detail is not None
        assert tool.target_detail({"query": "python asyncio"}) == (
            "search for: python asyncio (basic, about 1 credit)"
        )


class TestTheAuditLogOnDisk:
    """The CLI's decisions reach a file, so a run can be reconstructed.

    The audit log is only useful if it is written where the owner can find
    it. The wiring is new in Milestone 8 Stage 3, and a dropped `data_dir`
    or a misspelled filename would lose every decision while every other
    test stayed green.
    """

    def test_the_audit_log_is_written_to_the_data_directory(self, tmp_path):
        """The path the CLI builds for the audit log.

        Pinned by reading the source rather than by running a session: a
        full interactive session needs a provider and a terminal, and the
        thing being pinned here is one line of wiring.
        """
        source = Path(cli.__file__).read_text(encoding="utf-8")
        assert 'data_dir / "audit.jsonl"' in source
        assert "AuditLog(path=" in source

    async def test_a_decision_reaches_the_file(self, tmp_path):
        """And the file the CLI names really is written by the gate."""
        from casper.permissions.audit import AuditLog
        from casper.permissions.gate import PermissionGate
        from casper.core.models import ToolCall

        path = tmp_path / "audit.jsonl"
        gate = PermissionGate(audit=AuditLog(path=path))
        await gate.check(
            ToolCall(
                call_id="1",
                name="list_files",
                arguments={"path": "."},
                agent="developer",
            ),
            _build_tools(SystemConfig()).require("list_files"),
        )
        assert path.exists()
        assert "list_files" in path.read_text(encoding="utf-8")


class TestTheApprovalPrompt:
    async def test_yes_allows_the_tool(self, monkeypatch, capsys):
        monkeypatch.setattr("builtins.input", lambda prompt="": "yes")
        prompt = _ConsoleApprovalPrompt()
        allowed = await prompt.ask("read_file", PermissionTier.SENSITIVE, "a.txt")
        assert allowed
        assert "read_file" in capsys.readouterr().out

    async def test_the_target_is_named(self, monkeypatch, capsys):
        monkeypatch.setattr("builtins.input", lambda prompt="": "yes")
        prompt = _ConsoleApprovalPrompt()
        await prompt.ask("delete_file", PermissionTier.CRITICAL, "C:/a.txt")
        out = capsys.readouterr().out
        assert "C:/a.txt" in out

    async def test_the_tier_is_named(self, monkeypatch, capsys):
        monkeypatch.setattr("builtins.input", lambda prompt="": "no")
        prompt = _ConsoleApprovalPrompt(
            {PermissionTier.CRITICAL: "critical"}
        )
        await prompt.ask("delete_file", PermissionTier.CRITICAL, "C:/a.txt")
        assert "critical" in capsys.readouterr().out

    async def test_anything_but_yes_is_a_no(self, monkeypatch):
        for answer in ("no", "y", "sure", "", "YES PLEASE"):
            monkeypatch.setattr("builtins.input", lambda prompt="", a=answer: a)
            prompt = _ConsoleApprovalPrompt()
            allowed = await prompt.ask("t", PermissionTier.SENSITIVE, "d")
            assert not allowed, answer

    async def test_an_end_of_input_is_a_denial(self, monkeypatch):
        def raise_eof(prompt=""):
            raise EOFError

        monkeypatch.setattr("builtins.input", raise_eof)
        prompt = _ConsoleApprovalPrompt()
        allowed = await prompt.ask("t", PermissionTier.SENSITIVE, "d")
        assert not allowed

    async def test_an_interrupted_prompt_is_a_denial(self, monkeypatch):
        def interrupt(prompt=""):
            raise KeyboardInterrupt

        monkeypatch.setattr("builtins.input", interrupt)
        prompt = _ConsoleApprovalPrompt()
        allowed = await prompt.ask("t", PermissionTier.SENSITIVE, "d")
        assert not allowed
