"""What an agent is.

An agent is a declarative bundle: a name, a system prompt, the tools it may
call, the model it prefers, and the memory it may see.

**Adding an agent is adding a file** (D25). Nothing in the orchestrator or
the core knows the name of any particular agent, so a new bundle is picked up
without a code change — which is the ROADMAP Phase 3 Definition of Done item
this milestone has to prove.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.errors import ConfigError
from ..core.models import new_id

#: The memory scopes an agent may declare. `none` means it sees no memory at
#: all; `user` means it sees the owner's.
MEMORY_SCOPES = ("none", "user")


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    """One agent."""

    name: str
    description: str = ""
    system_prompt: str = ""
    #: The tools this agent may call. A tool that is not on this list never
    #: reaches the permission gate, let alone the executor (D26).
    tools: tuple[str, ...] = ()
    #: The model this agent prefers. Empty means "no preference" — the
    #: router's own choice stands.
    model: str = ""
    #: The memory this agent may see: `none` or `user`.
    memory_scope: str = "none"
    #: Words that point at this agent when nothing more explicit is said.
    keywords: tuple[str, ...] = ()
    #: Whether this agent is the fallback when nothing else matches.
    is_default: bool = False
    agent_id: str = field(default_factory=new_id)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ConfigError("an agent needs a name")
        if self.memory_scope not in MEMORY_SCOPES:
            raise ConfigError(
                f"the memory scope of agent {self.name!r} must be one of"
                f" {', '.join(MEMORY_SCOPES)}",
                hint="the scope decides which memories the agent may read",
            )

    def allows(self, tool: str) -> bool:
        """Whether this agent may call `tool`."""
        return tool in self.tools

    def summary(self) -> str:
        """One line for the owner."""
        tools = ", ".join(self.tools) if self.tools else "(none yet)"
        return f"{self.name:<12} {self.description or '(no description)'}\ttools: {tools}"


def parse_agent(raw: dict[str, Any]) -> AgentDefinition:
    """An agent definition from plain data.

    The file is the source of truth, so an invalid one is a loud failure:
    an agent that is half-understood is worse than no agent at all.
    """
    if not isinstance(raw, dict):
        raise ConfigError("an agent definition must be a JSON object")

    known = {
        "name",
        "description",
        "system_prompt",
        "tools",
        "model",
        "memory_scope",
        "keywords",
        "is_default",
        "id",
    }
    unknown = set(raw) - known
    if unknown:
        raise ConfigError(
            f"unknown key(s) in the agent definition: {', '.join(sorted(unknown))}"
        )

    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ConfigError("an agent definition needs a name")

    tools = raw.get("tools", [])
    if not isinstance(tools, list) or not all(
        isinstance(tool, str) for tool in tools
    ):
        raise ConfigError(f"the tools of agent {name!r} must be a list of names")

    keywords = raw.get("keywords", [])
    if not isinstance(keywords, list) or not all(
        isinstance(word, str) for word in keywords
    ):
        raise ConfigError(f"the keywords of agent {name!r} must be a list of words")

    for key in ("description", "system_prompt", "model"):
        value = raw.get(key, "")
        if not isinstance(value, str):
            raise ConfigError(f"the {key} of agent {name!r} must be text")

    return AgentDefinition(
        name=name,
        description=raw.get("description", ""),
        system_prompt=raw.get("system_prompt", ""),
        tools=tuple(tools),
        model=raw.get("model", ""),
        memory_scope=raw.get("memory_scope", "none"),
        keywords=tuple(keywords),
        is_default=bool(raw.get("is_default", False)),
        agent_id=raw.get("id", new_id()),
    )


def load_agent_file(path: Path) -> AgentDefinition:
    """An agent definition from a JSON file."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path.name} is not valid JSON: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"could not read {path.name}: {exc}") from exc
    try:
        return parse_agent(raw)
    except ConfigError as exc:
        raise ConfigError(f"{path.name}: {exc}") from exc


__all__ = [
    "MEMORY_SCOPES",
    "AgentDefinition",
    "load_agent_file",
    "parse_agent",
]
