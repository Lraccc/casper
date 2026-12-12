"""The agent subsystem: what an agent is, which agents exist, and which one.

Agents are declarative bundles loaded from files, so a new agent is a new
file and not a code change (ARCHITECTURE.md §3.5, D25).
"""

from .bundles import BUNDLES, builtin_agents, write_bundles
from .definition import (
    MEMORY_SCOPES,
    AgentDefinition,
    load_agent_file,
    parse_agent,
)
from .registry import AGENTS_DIRNAME, AgentRegistry, load_agents
from .selection import AgentSelection, AgentSelector

__all__ = [
    "AGENTS_DIRNAME",
    "BUNDLES",
    "MEMORY_SCOPES",
    "AgentDefinition",
    "AgentRegistry",
    "AgentSelection",
    "AgentSelector",
    "builtin_agents",
    "load_agent_file",
    "load_agents",
    "parse_agent",
    "write_bundles",
]
