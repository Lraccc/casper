"""The tool registry: every tool CASPER knows.

The registry is the only place a tool name appears. A tool is registered
once, with its schema and its risk class, and everything else — the model's
view of it, the gate's decision about it, the executor's run of it — looks it
up here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from ..core.errors import ConfigError
from ..core.models import PermissionTier
from .definition import ToolDefinition

logger = logging.getLogger("casper.tools.registry")


@dataclass(slots=True)
class ToolRegistry:
    """The tools CASPER knows, by name."""

    tools: dict[str, ToolDefinition] = field(default_factory=dict)

    def register(self, definition: ToolDefinition) -> ToolDefinition:
        """Add or replace a tool, and return it."""
        if definition.name in self.tools:
            logger.info(
                "tool replaced",
                extra={"context": {"tool": definition.name}},
            )
        self.tools[definition.name] = definition
        return definition

    def get(self, name: str) -> ToolDefinition | None:
        """One tool by name, or `None`."""
        return self.tools.get(name)

    def require(self, name: str) -> ToolDefinition:
        """One tool by name, or a clear failure."""
        definition = self.tools.get(name)
        if definition is None:
            raise ConfigError(
                f"no tool named {name!r} is known",
                hint="run /tools to see what is registered",
            )
        return definition

    def names(self) -> tuple[str, ...]:
        """Every registered tool name."""
        return tuple(self.tools)

    def all(self) -> list[ToolDefinition]:
        """Every registered tool."""
        return list(self.tools.values())

    def for_tier(self, tier: PermissionTier) -> list[ToolDefinition]:
        """The tools in one risk class."""
        return [tool for tool in self.tools.values() if tool.tier is tier]

    def schemas(self, names: tuple[str, ...] | list[str] = ()) -> list:
        """The schemas the model is shown.

        With no names, every tool's schema. With names, only those — which
        is how an agent's allowlist narrows what the model can even ask for.
        """
        selected = [self.tools[name] for name in names if name in self.tools]
        if names:
            missing = [name for name in names if name not in self.tools]
            if missing:
                logger.warning(
                    "an allowed tool is not registered",
                    extra={"context": {"tools": ", ".join(missing)}},
                )
            return [tool.schema for tool in selected]
        return [tool.schema for tool in self.tools.values()]

    def __len__(self) -> int:
        return len(self.tools)


__all__ = ["ToolRegistry"]
