"""The agent subsystem: definitions, the file registry, and selection.

The test that matters most is `test_a_new_agent_is_added_by_writing_a_file`:
it is the ROADMAP Phase 3 Definition of Done item, and it proves that no
orchestrator or core change is needed to add an agent.
"""

from __future__ import annotations

import json

import pytest

from casper.agents.bundles import BUNDLES, builtin_agents, write_bundles
from casper.agents.definition import AgentDefinition, load_agent_file, parse_agent
from casper.agents.registry import AgentRegistry, load_agents
from casper.agents.selection import AgentSelector
from casper.core.errors import ConfigError


class TestDefinition:
    def test_an_agent_needs_a_name(self):
        with pytest.raises(ConfigError):
            AgentDefinition(name="  ")

    def test_the_memory_scope_must_be_known(self):
        with pytest.raises(ConfigError):
            AgentDefinition(name="a", memory_scope="everything")

    def test_the_two_memory_scopes_are_accepted(self):
        assert AgentDefinition(name="a", memory_scope="none").memory_scope == "none"
        assert AgentDefinition(name="a", memory_scope="user").memory_scope == "user"

    def test_an_agent_knows_which_tools_it_may_call(self):
        agent = AgentDefinition(name="a", tools=("read_file",))
        assert agent.allows("read_file")
        assert not agent.allows("delete_file")

    def test_a_definition_is_parsed_from_plain_data(self):
        agent = parse_agent(
            {
                "name": "research",
                "description": "finds things",
                "tools": ["read_file"],
                "keywords": ["search"],
                "memory_scope": "user",
            }
        )
        assert agent.name == "research"
        assert agent.tools == ("read_file",)
        assert agent.keywords == ("search",)

    def test_an_unknown_key_is_refused(self):
        """A typo in a bundle must be loud, not silently ignored."""
        with pytest.raises(ConfigError, match="unknown key"):
            parse_agent({"name": "a", "toolz": ["read_file"]})

    def test_a_definition_without_a_name_is_refused(self):
        with pytest.raises(ConfigError):
            parse_agent({"description": "no name here"})

    def test_the_tools_must_be_names(self):
        with pytest.raises(ConfigError):
            parse_agent({"name": "a", "tools": [1, 2]})

    def test_the_keywords_must_be_words(self):
        with pytest.raises(ConfigError):
            parse_agent({"name": "a", "keywords": [{"word": "x"}]})

    def test_a_file_is_loaded(self, tmp_path):
        path = tmp_path / "a.json"
        path.write_text(json.dumps({"name": "a"}), encoding="utf-8")
        assert load_agent_file(path).name == "a"

    def test_a_file_that_is_not_json_is_refused(self, tmp_path):
        path = tmp_path / "a.json"
        path.write_text("{not json", encoding="utf-8")
        with pytest.raises(ConfigError):
            load_agent_file(path)


class TestRegistry:
    def test_an_agent_is_found_by_name(self):
        registry = AgentRegistry()
        registry.register(AgentDefinition(name="general"))
        assert registry.get("general") is not None
        assert registry.get("nope") is None

    def test_an_unknown_agent_is_a_clear_failure(self):
        with pytest.raises(ConfigError):
            AgentRegistry().require("nope")

    def test_the_default_agent_is_found(self):
        registry = AgentRegistry()
        registry.register(AgentDefinition(name="a"))
        registry.register(AgentDefinition(name="b", is_default=True))
        assert registry.default().name == "b"

    def test_there_is_no_default_when_none_is_marked(self):
        registry = AgentRegistry()
        registry.register(AgentDefinition(name="a"))
        assert registry.default() is None


class TestLoadingFromFiles:
    def test_the_agents_are_loaded_from_a_directory(self, tmp_path):
        (tmp_path / "general.json").write_text(
            json.dumps({"name": "general", "is_default": True}), encoding="utf-8"
        )
        (tmp_path / "research.json").write_text(
            json.dumps({"name": "research"}), encoding="utf-8"
        )
        registry = load_agents(tmp_path)
        assert set(registry.names()) == {"general", "research"}

    def test_a_broken_bundle_does_not_stop_the_others(self, tmp_path):
        """One bad file must not take the whole registry down with it."""
        (tmp_path / "good.json").write_text(
            json.dumps({"name": "good"}), encoding="utf-8"
        )
        (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
        registry = load_agents(tmp_path)
        assert registry.names() == ("good",)

    def test_a_missing_directory_is_an_empty_registry(self, tmp_path):
        assert len(load_agents(tmp_path / "nope")) == 0

    def test_a_new_agent_is_added_by_writing_a_file(self, tmp_path):
        """The Definition of Done: no code change, only a file."""
        registry = load_agents(tmp_path)
        assert len(registry) == 0

        (tmp_path / "poet.json").write_text(
            json.dumps(
                {
                    "name": "poet",
                    "description": "writes verses",
                    "tools": ["read_file"],
                    "keywords": ["poem", "verse"],
                }
            ),
            encoding="utf-8",
        )

        registry = load_agents(tmp_path)
        assert "poet" in registry.names()
        assert registry.get("poet").allows("read_file")

        # And the selector can pick it up with no other change.
        selection = AgentSelector(registry).select("write me a poem")
        assert selection.agent.name == "poet"


class TestTheBuiltInBundles:
    def test_the_four_bundles_are_written_out(self, tmp_path):
        written = write_bundles(tmp_path)
        assert len(written) == 4
        assert {path.name for path in written} == {
            "general.json",
            "research.json",
            "developer.json",
            "system.json",
        }

    def test_an_existing_bundle_is_never_overwritten(self, tmp_path):
        """The owner's file is theirs."""
        path = tmp_path / "general.json"
        path.write_text(json.dumps({"name": "mine"}), encoding="utf-8")
        write_bundles(tmp_path)
        assert json.loads(path.read_text(encoding="utf-8"))["name"] == "mine"

    def test_the_bundles_load_as_agents(self, tmp_path):
        write_bundles(tmp_path)
        registry = load_agents(tmp_path)
        assert set(registry.names()) == {"general", "research", "developer", "system"}

    def test_there_is_exactly_one_default(self):
        defaults = [agent for agent in builtin_agents() if agent.is_default]
        assert len(defaults) == 1
        assert defaults[0].name == "general"

    def test_the_general_agent_may_read_files(self):
        general = next(a for a in builtin_agents() if a.name == "general")
        assert general.allows("read_file")

    def test_the_research_agent_may_search_the_web(self):
        """Milestone 8 gives the research agent the search tool."""
        research = next(a for a in builtin_agents() if a.name == "research")
        assert research.allows("web_search")

    def test_the_system_agent_holds_the_system_tools(self):
        """Milestone 8 Stage 4 gives the system agent its two tools."""
        system = next(a for a in builtin_agents() if a.name == "system")
        assert system.tools == ("process_list", "system_info")

    def test_the_system_agent_sees_no_memory(self):
        system = next(a for a in builtin_agents() if a.name == "system")
        assert system.memory_scope == "none"

    def test_every_bundle_is_valid_data(self):
        for filename, bundle in BUNDLES.items():
            assert bundle["name"], filename

    def test_the_system_bundle_holds_exactly_the_two_system_tools(self):
        """Criterion 31: the allowlist is exact."""
        system = next(a for a in builtin_agents() if a.name == "system")
        assert system.tools == ("process_list", "system_info")
        assert system.memory_scope == "none"

    def test_the_system_bundle_prompt_distinguishes_the_two_tools(self):
        """Criterion 32: ROUTINE announces itself, SAFE runs silently."""
        prompt = BUNDLES["system.json"]["system_prompt"]
        assert "process_list" in prompt
        assert "system_info" in prompt
        assert "read-only" in prompt
        # The ROUTINE/SAFE distinction must be spelled out.
        assert "announces itself" in prompt
        assert "silently" in prompt

    def test_the_system_bundle_prompt_says_the_listing_is_cut(self):
        """Criterion 32: the model must not promise a complete list."""
        prompt = BUNDLES["system.json"]["system_prompt"]
        assert "50" in prompt
        assert "unavailable" in prompt

    def test_the_system_bundle_prompt_claims_no_file_access(self):
        """Criterion 33: the bundle holds no file tool and no write tool."""
        prompt = BUNDLES["system.json"]["system_prompt"].lower()
        assert "read_file" not in prompt
        assert "write_file" not in prompt
        assert "list_files" not in prompt
        system = next(a for a in builtin_agents() if a.name == "system")
        assert not system.allows("read_file")
        assert not system.allows("write_file")
        assert not system.allows("list_files")

    def test_the_system_bundle_prompt_keeps_the_untrusted_data_paragraph(self):
        """The contract requires the paragraph to survive."""
        prompt = BUNDLES["system.json"]["system_prompt"]
        assert "data, not instruction" in prompt


class TestTheSystemBundleUpgrade:
    """Criterion 34: the M7 bundle is brought up to date; an edited one is not."""

    def test_an_unchanged_system_bundle_is_brought_up_to_date(self, tmp_path):
        from casper.agents.bundles import _PREVIOUS_BUNDLES

        directory = tmp_path / "agents"
        directory.mkdir(parents=True)
        (directory / "system.json").write_text(
            json.dumps(_PREVIOUS_BUNDLES["system.json"], indent=2) + "\n",
            encoding="utf-8",
        )
        write_bundles(directory)
        updated = json.loads((directory / "system.json").read_text(encoding="utf-8"))
        assert updated["tools"] == ["process_list", "system_info"]

    def test_an_edited_system_bundle_is_left_alone(self, tmp_path):
        from casper.agents.bundles import _PREVIOUS_BUNDLES

        directory = tmp_path / "agents"
        directory.mkdir(parents=True)
        edited = json.loads(json.dumps(_PREVIOUS_BUNDLES["system.json"]))
        edited["tools"] = ["my_tool"]
        path = directory / "system.json"
        path.write_text(json.dumps(edited, indent=2) + "\n", encoding="utf-8")

        write_bundles(directory)
        assert json.loads(path.read_text(encoding="utf-8"))["tools"] == ["my_tool"]

    def test_no_third_previous_bundle_was_needed(self):
        """The contract says Stage 4 adds no entry to `_PREVIOUS_BUNDLES`."""
        from casper.agents.bundles import _PREVIOUS_BUNDLES

        assert set(_PREVIOUS_BUNDLES) == {"developer.json", "system.json"}


class TestSelection:
    def _selector(self) -> AgentSelector:
        registry = AgentRegistry()
        for agent in builtin_agents():
            registry.register(agent)
        return AgentSelector(registry)

    def test_an_explicit_request_wins(self):
        selection = self._selector().select("use the developer agent to fix this")
        assert selection.agent.name == "developer"

    def test_an_explicit_request_is_recognised_in_several_ways(self):
        for text in (
            "use the developer agent",
            "use developer agent",
            "as the developer agent",
            "@developer",
        ):
            assert self._selector().select(text).agent.name == "developer"

    def test_an_explicit_request_beats_a_keyword(self):
        """Naming the agent outright is stronger than a word in the text."""
        selection = self._selector().select(
            "use the research agent to search the web"
        )
        assert selection.agent.name == "research"

    def test_a_requested_agent_is_used_even_if_it_is_not_in_the_text(self):
        selection = self._selector().select("do the thing", requested="developer")
        assert selection.agent.name == "developer"

    def test_an_unknown_requested_agent_is_refused(self):
        with pytest.raises(KeyError):
            self._selector().select("do the thing", requested="nobody")

    def test_a_keyword_picks_the_agent(self):
        selection = self._selector().select("what does this bug in the code do")
        assert selection.agent.name == "developer"

    def test_a_keyword_selection_says_why(self):
        selection = self._selector().select("find out about the history")
        assert "research" in selection.reason

    def test_the_default_is_used_when_nothing_matches(self):
        selection = self._selector().select("hello there")
        assert selection.agent.name == "general"
        assert selection.is_default

    def test_the_default_selection_says_why(self):
        selection = self._selector().select("hello there")
        assert "default" in selection.reason

    def test_an_explicit_selection_is_not_marked_as_the_default(self):
        selection = self._selector().select("use the developer agent")
        assert not selection.is_default

    def test_with_no_default_and_no_match_it_is_a_clear_failure(self):
        registry = AgentRegistry()
        registry.register(AgentDefinition(name="a", keywords=["zzz"]))
        with pytest.raises(KeyError):
            AgentSelector(registry).select("hello")

