"""The permission gate: the only path to a side effect.

Four tiers, four behaviours (ARCHITECTURE.md §3.17):

| Tier | Behaviour |
|---|---|
| `SAFE` | Auto-approved. Still audited. |
| `ROUTINE` | Auto-approved, and announced to the owner. |
| `SENSITIVE` | Asked each time. A timeout is a denial. |
| `CRITICAL` | Asked **every** time, naming the exact target. A stored preference can never auto-approve it. |

**Three rules the gate must never break**, because the Phase 3 Definition of
Done requires each of them:

1. A denial is recoverable — it is reported as an error the model can
   respond to, and the run continues.
2. A timed-out prompt is a denial, never an approval.
3. The critical tier always asks, naming the target, regardless of any
   stored preference. There is no "delete everything" shortcut.

**The gate decides, it does not execute.** It never touches the OS, and it
never runs a tool. That separation is what makes the audit trail complete:
every decision is recorded here, whether the tool then ran or not.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Protocol

from ..core.logging import redact
from ..core.models import Decision, PermissionDecision, PermissionTier, ToolCall
from ..tools.definition import ToolDefinition

logger = logging.getLogger("casper.permissions.gate")

#: How long the owner has to answer before a prompt is a denial.
DEFAULT_PROMPT_TIMEOUT_SECONDS = 60.0


class ApprovalPrompt(Protocol):
    """Asks the owner whether a tool may run.

    The implementation owns the terminal. It must answer `False` — never
    `True` — when it cannot ask: a timeout is a denial, and so is an
    unreadable terminal.
    """

    async def ask(
        self, tool: str, tier: PermissionTier, detail: str
    ) -> bool: ...


@dataclass(frozen=True, slots=True)
class _Outcome:
    """What the gate decided."""

    decision: PermissionDecision
    #: The target to name in the prompt, for the tiers that must name it.
    detail: str


class PermissionGate:
    """Decides whether a tool may run."""

    def __init__(
        self,
        prompt: ApprovalPrompt | None = None,
        *,
        audit=None,
        timeout_seconds: float = DEFAULT_PROMPT_TIMEOUT_SECONDS,
        preferences: dict[str, bool] | None = None,
    ) -> None:
        """Bind the gate to a way of asking the owner.

        `preferences` are the owner's stored answers for the *sensitive*
        tier. They are deliberately ignored for the critical tier: a stored
        "yes" must never auto-approve a destructive action.
        """
        self._prompt = prompt
        self._audit = audit
        self._timeout = timeout_seconds
        self._preferences = dict(preferences or {})

    @property
    def preferences(self) -> dict[str, bool]:
        """The owner's stored answers."""
        return dict(self._preferences)

    def set_preference(self, tool: str, allowed: bool) -> None:
        """Remember the owner's answer for a tool."""
        self._preferences[tool] = allowed

    async def check(
        self,
        call: ToolCall,
        definition: ToolDefinition,
        *,
        detail: str = "",
    ) -> PermissionDecision:
        """Decide whether `call` may run, and record the decision.

        `detail` names the exact target for the tiers that must name it.
        """
        outcome = await self._decide(call, definition, detail)
        self._record(outcome.decision)
        return outcome.decision

    async def _decide(
        self,
        call: ToolCall,
        definition: ToolDefinition,
        detail: str,
    ) -> _Outcome:
        """The decision, before it is recorded."""
        tier = definition.tier
        named = detail or call.name

        if tier is PermissionTier.SAFE:
            return self._decide_now(
                call, tier, Decision.AUTO, "safe: it changes nothing"
            )
        if tier is PermissionTier.ROUTINE:
            return self._decide_now(
                call, tier, Decision.AUTO, "routine: approved by default"
            )

        # Sensitive and critical both ask. The only difference is that a
        # stored preference may answer for the sensitive tier and never for
        # the critical one.
        if tier is PermissionTier.SENSITIVE:
            stored = self._preferences.get(call.name)
            if stored is True:
                return self._decide_now(
                    call, tier, Decision.AUTO, "you said yes to this before"
                )
            if stored is False:
                return self._decide_now(
                    call, tier, Decision.DENIED, "you said no to this before"
                )

        if self._prompt is None:
            return self._decide_now(
                call,
                tier,
                Decision.DENIED,
                "there is no way to ask you, so the tool was not run",
            )

        try:
            allowed = await asyncio.wait_for(
                self._prompt.ask(call.name, tier, named),
                timeout=self._timeout,
            )
        except asyncio.TimeoutError:
            # A timeout is a denial. Never an approval.
            logger.info(
                "permission prompt timed out, so the tool was not run",
                extra={"context": {"tool": call.name, "agent": call.agent}},
            )
            return self._decide_now(
                call, tier, Decision.TIMED_OUT, "you did not answer in time"
            )
        except Exception as exc:
            logger.warning(
                "permission prompt failed, so the tool was not run",
                extra={
                    "context": {
                        "tool": call.name,
                        "agent": call.agent,
                        "error": str(exc),
                    }
                },
            )
            return self._decide_now(
                call,
                tier,
                Decision.DENIED,
                f"the question could not be asked ({exc}), so the tool was not run",
            )

        if allowed:
            return self._decide_now(call, tier, Decision.APPROVED, "you said yes")
        return self._decide_now(call, tier, Decision.DENIED, "you said no")

    def _decide_now(
        self,
        call: ToolCall,
        tier: PermissionTier,
        decision: Decision,
        reason: str,
    ) -> _Outcome:
        """The recorded decision.

        The arguments are redacted on the way in, so a decision never holds
        a payload - the content a file is written with, say. The audit log
        redacts again on the way out; masking twice is harmless, and the
        in-memory decision is then safe to keep too.
        """
        return _Outcome(
            decision=PermissionDecision(
                tool=call.name,
                tier=tier,
                decision=decision,
                reason=reason,
                arguments=redact(dict(call.arguments)),
                agent=call.agent,
            ),
            detail=call.name,
        )

    def _record(self, decision: PermissionDecision) -> None:
        """Write the decision to the audit log, if there is one."""
        if self._audit is None:
            return
        self._audit.record(decision)

    def announce(self, decision: PermissionDecision, detail: str = "") -> str:
        """The line the owner sees for an auto-approved routine call.

        A routine call runs without asking, so the announcement is the only
        place its target is named: `list_files` says which directory it
        listed. The tiers that ask have already named their target in the
        prompt, so they need no second mention.
        """
        if decision.tier is PermissionTier.ROUTINE:
            line = f"[tool] {decision.tool} ({decision.reason})"
            if detail and detail != decision.tool:
                line = f"{line} - {detail}"
            return line
        return f"[tool] {decision.tool}"


__all__ = [
    "ApprovalPrompt",
    "DEFAULT_PROMPT_TIMEOUT_SECONDS",
    "PermissionGate",
]
