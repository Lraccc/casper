"""The limits on one agent run.

Three hard limits (D27):

| Limit | Default | Why |
|---|---|---|
| Max tool calls per run | 8 | Stops a model that keeps proposing tools. |
| Wall-clock timeout per run | 120s | The v1 provider is already 20–40s per call (D10). |
| Max nesting depth | 1 | No agent may call another agent in this milestone. |

A limit that is hit is **reported**, not retried. The run ends cleanly and
says which limit it was — a limit that silently stopped the run would leave
the owner guessing why the answer is short.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

#: The defaults, from D27.
DEFAULT_MAX_TOOL_CALLS = 8
DEFAULT_TIMEOUT_SECONDS = 120.0
DEFAULT_MAX_DEPTH = 1


class LimitReached(Exception):
    """A limit was hit. The run ends, and says which one."""

    def __init__(self, limit: str, detail: str) -> None:
        super().__init__(detail)
        self.limit = limit
        self.detail = detail


@dataclass(slots=True)
class RunLimits:
    """The limits of one run, and what has been used so far."""

    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_depth: int = DEFAULT_MAX_DEPTH

    tool_calls: int = 0
    depth: int = 1
    started_at: float = field(default_factory=time.monotonic)

    @property
    def elapsed(self) -> float:
        """How long the run has been going, in seconds."""
        return time.monotonic() - self.started_at

    def check_depth(self, depth: int) -> None:
        """Refuse a run that nests deeper than the limit allows."""
        if depth > self.max_depth:
            raise LimitReached(
                "nesting depth",
                f"an agent may not call another agent (depth limit: {self.max_depth})",
            )

    def check_time(self) -> None:
        """Refuse to go on once the wall clock is spent."""
        if self.elapsed > self.timeout_seconds:
            raise LimitReached(
                "wall clock",
                f"the run took longer than {self.timeout_seconds:.0f}s, so I stopped",
            )

    def count_tool_call(self) -> None:
        """Count a tool call, and refuse the one that goes over the limit."""
        if self.tool_calls >= self.max_tool_calls:
            raise LimitReached(
                "tool calls",
                f"the agent used all {self.max_tool_calls} tool calls it was allowed",
            )
        self.tool_calls += 1

    def reset_clock(self) -> None:
        """Start the clock again — after a pause the owner caused, say."""
        self.started_at = time.monotonic()

    def reset(self) -> None:
        """Start a fresh run: the clock again, and the tool-call count to zero.

        The limits belong to a run, not to a session. The orchestrator calls
        this before every run, so a second request in the same session does
        not inherit the first one's spent budget.
        """
        self.tool_calls = 0
        self.started_at = time.monotonic()


__all__ = [
    "DEFAULT_MAX_DEPTH",
    "DEFAULT_MAX_TOOL_CALLS",
    "DEFAULT_TIMEOUT_SECONDS",
    "LimitReached",
    "RunLimits",
]
