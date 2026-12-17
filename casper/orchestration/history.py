"""The record of one agent run.

Everything that happened, in order, so the run can be reconstructed
afterwards: the agent, the model, every tool call, every permission
decision, the outcome, how long it took and how many tokens it used.

The ROADMAP Phase 3 Definition of Done asks for exactly this — *"every run
is reconstructable from the logs"* — so the history is what the audit log
and the transcript are both read back from.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..core.logging import redact
from ..core.models import Decision, PermissionDecision, PermissionTier, ToolCall
from ..providers.events import Usage


@dataclass(frozen=True, slots=True)
class ToolCallRecord:
    """One tool call, as it happened."""

    call_id: str
    tool: str
    arguments: dict[str, object]
    agent: str
    #: Whether the tool ran and produced its output.
    succeeded: bool = False
    #: What went wrong, when something did.
    error: str | None = None
    #: How long the tool took.
    seconds: float = 0.0


@dataclass(slots=True)
class RunHistory:
    """Everything that happened in one run."""

    agent: str
    model: str = ""
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    decisions: list[PermissionDecision] = field(default_factory=list)
    usage: Usage | None = None
    #: The model the provider actually answered with.
    answered_by: str | None = None
    #: The final answer, or the reason the run ended.
    outcome: str = ""
    #: Whether the run produced an answer.
    succeeded: bool = False
    #: Which limit was hit, when one was.
    limit: str = ""
    started_at: float = field(default_factory=time.monotonic)
    seconds: float = 0.0
    #: The correlation ID of the request this run answered. It is the key a
    #: surface indexes runs by, and it ties a run to the permission
    #: decisions and the provider calls that belong to it.
    request_id: str = ""

    def record_call(
        self,
        call: ToolCall,
        *,
        succeeded: bool,
        error: str | None = None,
        seconds: float = 0.0,
    ) -> ToolCallRecord:
        """Record one tool call.

        The arguments are redacted on the way in: the history is plaintext
        at rest, and a payload — the content a file is written with, say —
        must not be copied into it.
        """
        record = ToolCallRecord(
            call_id=call.call_id,
            tool=call.name,
            arguments=redact(dict(call.arguments)),
            agent=call.agent,
            succeeded=succeeded,
            error=error,
            seconds=round(seconds, 3),
        )
        self.tool_calls.append(record)
        return record

    def record_decision(self, decision: PermissionDecision) -> None:
        """Record one permission decision."""
        self.decisions.append(decision)

    def denied(self) -> list[PermissionDecision]:
        """The decisions that stopped a tool."""
        return [
            decision
            for decision in self.decisions
            if decision.decision in (Decision.DENIED, Decision.TIMED_OUT)
        ]

    def summary(self) -> str:
        """One line for the owner."""
        return (
            f"{self.agent} -> {self.answered_by or self.model or 'no model'}: "
            f"{len(self.tool_calls)} tool call(s), "
            f"{len(self.denied())} refusal(s), "
            f"{self.seconds:.2f}s"
            + (f", limit: {self.limit}" if self.limit else "")
        )


__all__ = ["RunHistory", "ToolCallRecord"]
