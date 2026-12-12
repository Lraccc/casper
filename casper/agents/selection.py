"""Choosing an agent, and saying why.

Selection order:

1. **Explicit request** — the owner named the agent ("use the developer
   agent"). It wins over everything else.
2. **Keyword match** — the request contains one of an agent's keywords.
3. **The default** — the fallback, when nothing else matched.

The reason is always reported, like the model router does: a request
answered by an unexpected agent is a request answered by the wrong agent,
and the owner should be able to see which one it was.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .definition import AgentDefinition
from .registry import AgentRegistry

#: How an agent's name is recognised in a request: "use the developer agent",
#: "as the developer agent", "@developer".
_NAME_PATTERN = (
    r"(?:\buse\s+(?:the\s+)?|\bas\s+(?:the\s+)?|@)"
    r"(?P<name>[\w-]+)\s*(?:agent)?\b"
)


@dataclass(frozen=True, slots=True)
class AgentSelection:
    """The chosen agent, and why."""

    agent: AgentDefinition
    reason: str
    #: Whether the default was used because nothing better matched.
    is_default: bool = False

    def explain(self) -> str:
        """A sentence the owner can read."""
        return self.reason


class AgentSelector:
    """Picks an agent for a request."""

    def __init__(self, registry: AgentRegistry) -> None:
        self._registry = registry

    @property
    def registry(self) -> AgentRegistry:
        """The agents this chooses from."""
        return self._registry

    def select(self, text: str, *, requested: str | None = None) -> AgentSelection:
        """The agent for a request."""
        if requested:
            agent = self._registry.get(requested)
            if agent is None:
                raise KeyError(f"no agent named {requested!r} is known")
            return AgentSelection(
                agent=agent,
                reason=f"you asked for the {agent.name} agent",
            )

        explicit = self._explicit(text)
        if explicit is not None:
            return explicit

        keyword = self._keyword(text)
        if keyword is not None:
            return keyword

        default = self._registry.default()
        if default is None:
            raise KeyError("no agent is registered")
        return AgentSelection(
            agent=default,
            reason=(
                f"nothing matched that request, so I used the default agent"
                f" ({default.name})"
            ),
            is_default=True,
        )

    def _explicit(self, text: str) -> AgentSelection | None:
        """An agent the owner named outright."""
        lowered = text.lower()
        for match in re.finditer(_NAME_PATTERN, lowered):
            name = match.group("name")
            agent = self._registry.get(name)
            if agent is not None:
                return AgentSelection(
                    agent=agent,
                    reason=f"you asked for the {agent.name} agent",
                )
        return None

    def _keyword(self, text: str) -> AgentSelection | None:
        """The agent whose keywords the request contains."""
        lowered = text.lower()
        for agent in self._registry.all():
            for word in agent.keywords:
                if word and word.lower() in lowered:
                    return AgentSelection(
                        agent=agent,
                        reason=(
                            f"the request mentions {word!r}, so I used the"
                            f" {agent.name} agent"
                        ),
                    )
        return None


__all__ = ["AgentSelection", "AgentSelector"]
