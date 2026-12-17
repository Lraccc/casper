"""The audit log: every permission decision, forever.

Approved, denied, auto-approved and timed-out alike. Each entry carries the
tool, its arguments, the agent that asked, the tier, the decision and the
time — so a run can be reconstructed afterwards from the log alone.

**The arguments are treated as potentially sensitive.** They are what the
owner asked the tool to do, and a path can name a file the owner would rather
not have written down twice. They are recorded, because a decision that does
not say what was asked for cannot be reviewed — but they are written through
the logging boundary's redaction, so a secret that ends up in an argument is
masked rather than stored.

**This log is plaintext at rest.** Like the transcript and the memory store
(D23), it is an unencrypted file or table. Nothing here changes that.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.logging import redact
from ..core.models import Decision, PermissionDecision, PermissionTier

logger = logging.getLogger("casper.permissions.audit")


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """One recorded decision."""

    tool: str
    tier: PermissionTier
    decision: Decision
    agent: str
    arguments: dict[str, Any]
    reason: str
    timestamp: datetime
    #: The request that caused the decision, when it is known.
    request_id: str = ""
    #: The question this decision settles, when it is known.
    prompt_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        """The entry as plain data, ready to be written."""
        return {
            "tool": self.tool,
            "tier": self.tier.value,
            "decision": self.decision.value,
            "agent": self.agent,
            "arguments": self.arguments,
            "reason": self.reason,
            "timestamp": self.timestamp.isoformat(),
            "request_id": self.request_id,
            "prompt_id": self.prompt_id,
        }

    def summary(self) -> str:
        """One line for the owner."""
        return (
            f"{self.timestamp.isoformat(timespec='seconds')} "
            f"{self.decision.value:<10} {self.tool} "
            f"[{self.tier.value}] agent={self.agent or 'unknown'}"
        )


@dataclass(slots=True)
class AuditLog:
    """The decisions, in order.

    The log keeps them in memory and writes them out as JSON lines. An
    in-memory log is enough for a session; a file is enough for afterwards.
    """

    entries: list[AuditEntry] = field(default_factory=list)
    path: Path | None = None

    def record(self, decision: PermissionDecision) -> AuditEntry:
        """Record one decision, and return the entry."""
        entry = AuditEntry(
            tool=decision.tool,
            tier=decision.tier,
            decision=decision.decision,
            agent=decision.agent,
            arguments=redact(dict(decision.arguments)),
            reason=decision.reason,
            timestamp=decision.timestamp,
            request_id=decision.request_id,
            prompt_id=decision.prompt_id,
        )
        self.entries.append(entry)
        logger.info(
            "permission decided",
            extra={
                "context": {
                    "tool": entry.tool,
                    "tier": entry.tier.value,
                    "decision": entry.decision.value,
                    "agent": entry.agent,
                }
            },
        )
        self._write(entry)
        return entry

    def for_tool(self, tool: str) -> list[AuditEntry]:
        """The decisions about one tool."""
        return [entry for entry in self.entries if entry.tool == tool]

    def decisions(self) -> list[Decision]:
        """Every decision, in order."""
        return [entry.decision for entry in self.entries]

    def _write(self, entry: AuditEntry) -> None:
        """Append the entry to the file, if the log has one."""
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry.to_dict(), default=str) + "\n")
        except OSError as exc:
            # A log that cannot be written must not break the run; the
            # decision is still recorded in memory.
            logger.warning(
                "the audit log could not be written",
                extra={"context": {"path": str(self.path), "error": str(exc)}},
            )

    def summary(self) -> str:
        """One line per decision, for the owner."""
        if not self.entries:
            return "No permission decisions have been made."
        return "\n".join(entry.summary() for entry in self.entries)


__all__ = ["AuditEntry", "AuditLog"]
