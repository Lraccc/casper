"""The agent registry: the agents CASPER knows.

Agents live in files under `<data_dir>/agents/` (D25). The registry loads
them, looks them up by name, and lists them.

**A new agent is a new file.** Nothing here or anywhere else needs to know
the name of an agent in advance — which is exactly what the ROADMAP Phase 3
Definition of Done asks for, and what the registry test proves.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from ..core.errors import ConfigError
from .definition import AgentDefinition, load_agent_file

logger = logging.getLogger("casper.agents.registry")

#: The directory, under the data directory, where agent bundles live.
AGENTS_DIRNAME = "agents"


@dataclass(slots=True)
class AgentRegistry:
    """The agents CASPER knows, by name."""

    agents: dict[str, AgentDefinition] = field(default_factory=dict)

    def register(self, definition: AgentDefinition) -> AgentDefinition:
        """Add or replace an agent, and return it."""
        if definition.name in self.agents:
            logger.info(
                "agent replaced",
                extra={"context": {"agent": definition.name}},
            )
        self.agents[definition.name] = definition
        return definition

    def get(self, name: str) -> AgentDefinition | None:
        """One agent by name, or `None`."""
        return self.agents.get(name)

    def require(self, name: str) -> AgentDefinition:
        """One agent by name, or a clear failure."""
        definition = self.agents.get(name)
        if definition is None:
            raise ConfigError(
                f"no agent named {name!r} is known",
                hint="run /agents to see what is registered",
            )
        return definition

    def all(self) -> list[AgentDefinition]:
        """Every agent."""
        return list(self.agents.values())

    def names(self) -> tuple[str, ...]:
        """Every agent name."""
        return tuple(self.agents)

    def default(self) -> AgentDefinition | None:
        """The agent used when nothing else matches."""
        for agent in self.agents.values():
            if agent.is_default:
                return agent
        return None

    def __len__(self) -> int:
        return len(self.agents)


def load_agents(directory: Path) -> AgentRegistry:
    """Load every agent bundle in a directory.

    A file that cannot be read is reported and skipped, so one broken bundle
    does not stop the rest from loading. A directory that does not exist
    yields an empty registry.
    """
    registry = AgentRegistry()
    if not directory.exists():
        return registry
    for path in sorted(directory.glob("*.json")):
        try:
            registry.register(load_agent_file(path))
        except ConfigError as exc:
            logger.warning(
                "an agent bundle could not be loaded",
                extra={"context": {"file": path.name, "error": str(exc)}},
            )
    return registry


__all__ = ["AGENTS_DIRNAME", "AgentRegistry", "load_agents"]
