"""The orchestration subsystem: the loop, the limits, and the record.

The orchestrator is where an agent, a model, the permission gate and the
tools meet. It is the only place that knows the order those things happen
in (ARCHITECTURE.md §3.6, §5.1).
"""

from .history import RunHistory, ToolCallRecord
from .limits import (
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_TOOL_CALLS,
    DEFAULT_TIMEOUT_SECONDS,
    LimitReached,
    RunLimits,
)
from .orchestrator import (
    UNTRUSTED_END,
    UNTRUSTED_NOTICE,
    UNTRUSTED_START,
    Orchestrator,
    RunResult,
)

__all__ = [
    "DEFAULT_MAX_DEPTH",
    "DEFAULT_MAX_TOOL_CALLS",
    "DEFAULT_TIMEOUT_SECONDS",
    "UNTRUSTED_END",
    "UNTRUSTED_NOTICE",
    "UNTRUSTED_START",
    "LimitReached",
    "Orchestrator",
    "RunHistory",
    "RunLimits",
    "RunResult",
    "ToolCallRecord",
]
