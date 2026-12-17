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
from typing import Any, Awaitable, Callable, Protocol

from ..core.logging import correlation_id, redact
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


class ContextualApprovalPrompt(Protocol):
    """A prompt that wants the decision's full context.

    The three-argument `ApprovalPrompt` is what every surface has always
    implemented. A prompt that can show more — the redacted arguments, the
    correlation ID — implements this as well, and the gate uses it when it
    is there. The three-argument form stays the contract: a surface that
    only shows the tool, the tier and the target is a complete prompt.

    A prompt that wants to *name* the question is given the `prompt_id` the
    gate minted for it. The gate puts that same id on the decision, so a
    surface can tell which question was answered rather than guessing from
    the tool name.
    """

    async def ask_with_context(
        self,
        tool: str,
        tier: PermissionTier,
        detail: str,
        arguments: dict[str, Any],
        request_id: str,
        prompt_id: str = "",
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
        bus=None,
        timeout_seconds: float = DEFAULT_PROMPT_TIMEOUT_SECONDS,
        preferences: dict[str, bool] | None = None,
    ) -> None:
        """Bind the gate to a way of asking the owner.

        `preferences` are the owner's stored answers for the *sensitive*
        tier. They are deliberately ignored for the critical tier: a stored
        "yes" must never auto-approve a destructive action.

        `bus` is the optional event bus. When one is attached the gate
        publishes `permission.decision` after it decides. The
        `permission.pending` announcement belongs to whoever is asking —
        the HUD prompt when the HUD is the surface, the composite when the
        terminal is — so that a question is announced exactly once, by the
        surface that owns it. The gate publishes; it never approves.
        """
        self._prompt = prompt
        self._audit = audit
        self._bus = bus
        self._timeout = timeout_seconds
        self._preferences = dict(preferences or {})
        self._prompt_counter = 0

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
        request_id: str = "",
    ) -> PermissionDecision:
        """Decide whether `call` may run, and record the decision.

        `detail` names the exact target for the tiers that must name it.

        `request_id` ties the decision to the request that caused it. When
        it is not given, the correlation ID in effect is used — the gate is
        called from inside a run, which has one.
        """
        outcome = await self._decide(call, definition, detail, request_id)
        self._record(outcome.decision)
        decision = outcome.decision
        self._emit(
            "permission.decision",
            {
                "tool": decision.tool,
                "tier": decision.tier.value,
                "decision": decision.decision.value,
                "reason": decision.reason,
                "agent": decision.agent,
                # The question this decision settles. A surface matches on
                # it, so one decision removes one question and not every
                # question that happens to be about the same tool.
                "prompt_id": decision.prompt_id,
            },
            decision.request_id,
        )
        return decision

    async def _decide(
        self,
        call: ToolCall,
        definition: ToolDefinition,
        detail: str,
        request_id: str = "",
    ) -> _Outcome:
        """The decision, before it is recorded."""
        tier = definition.tier
        named = detail or call.name
        cid = request_id or correlation_id.get()

        if tier is PermissionTier.SAFE:
            return self._decide_now(
                call, tier, Decision.AUTO, "safe: it changes nothing", cid
            )
        if tier is PermissionTier.ROUTINE:
            return self._decide_now(
                call, tier, Decision.AUTO, "routine: approved by default", cid
            )

        # Sensitive and critical both ask. The only difference is that a
        # stored preference may answer for the sensitive tier and never for
        # the critical one.
        if tier is PermissionTier.SENSITIVE:
            stored = self._preferences.get(call.name)
            if stored is True:
                return self._decide_now(
                    call, tier, Decision.AUTO, "you said yes to this before", cid
                )
            if stored is False:
                return self._decide_now(
                    call, tier, Decision.DENIED, "you said no to this before", cid
                )

        if self._prompt is None:
            return self._decide_now(
                call,
                tier,
                Decision.DENIED,
                "there is no way to ask you, so the tool was not run",
                cid,
            )

        # The question gets its id here, before it is asked. The surface
        # that asks uses it to label the question it puts on screen, and
        # the decision carries it, so a surface can tell which question was
        # answered. A question that never reaches a surface still has an
        # id: the id names the question, not the question's screen.
        self._prompt_counter += 1
        prompt_id = f"q-{self._prompt_counter}"
        try:
            allowed = await asyncio.wait_for(
                self._ask(call, tier, named, cid, prompt_id),
                timeout=self._timeout,
            )
        except asyncio.TimeoutError:
            # A timeout is a denial. Never an approval.
            logger.info(
                "permission prompt timed out, so the tool was not run",
                extra={"context": {"tool": call.name, "agent": call.agent}},
            )
            return self._decide_now(
                call,
                tier,
                Decision.TIMED_OUT,
                "you did not answer in time",
                cid,
                prompt_id,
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
                cid,
                prompt_id,
            )

        if allowed:
            return self._decide_now(
                call, tier, Decision.APPROVED, "you said yes", cid, prompt_id
            )
        return self._decide_now(
            call, tier, Decision.DENIED, "you said no", cid, prompt_id
        )

    async def _ask(
        self,
        call: ToolCall,
        tier: PermissionTier,
        detail: str,
        request_id: str,
        prompt_id: str = "",
    ) -> bool:
        """Put the question to the prompt.

        A prompt that wants the decision's full context — the redacted
        arguments, the correlation ID and the question's id — is given it.
        The three-argument form is what every surface has always
        implemented, and it stays the contract: showing the tool, the tier
        and the exact target is a complete question.
        """
        assert self._prompt is not None
        contextual = getattr(self._prompt, "ask_with_context", None)
        if contextual is not None:
            return await contextual(
                call.name,
                tier,
                detail,
                redact(dict(call.arguments)),
                request_id,
                prompt_id,
            )
        return await self._prompt.ask(call.name, tier, detail)

    def _decide_now(
        self,
        call: ToolCall,
        tier: PermissionTier,
        decision: Decision,
        reason: str,
        request_id: str = "",
        prompt_id: str = "",
    ) -> _Outcome:
        """The recorded decision.

        The arguments are redacted on the way in, so a decision never holds
        a payload — the content a file is written with, say. The audit log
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
                request_id=request_id,
                prompt_id=prompt_id,
            ),
            detail=call.name,
        )

    def _record(self, decision: PermissionDecision) -> None:
        """Write the decision to the audit log, if there is one."""
        if self._audit is None:
            return
        self._audit.record(decision)

    def _emit(self, type: str, data: dict[str, Any], request_id: str = "") -> None:
        """Publish to the event bus, if one is attached.

        A bus that is full or broken must never stop a decision: the
        decision is the security-relevant part, and the event is only
        reporting. A failure here is logged and swallowed.
        """
        if self._bus is None:
            return
        try:
            self._bus.emit(type, data, request_id=request_id)
        except Exception as exc:  # pragma: no cover - the bus never raises
            logger.warning(
                "the event bus refused a permission event",
                extra={"context": {"type": type, "error": str(exc)}},
            )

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
                line = f"{line} — {detail}"
            return line
        return f"[tool] {decision.tool}"


__all__ = [
    "ApprovalPrompt",
    "ContextualApprovalPrompt",
    "DEFAULT_PROMPT_TIMEOUT_SECONDS",
    "PermissionGate",
]
