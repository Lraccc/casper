"""The composite approval prompt: one question, one surface.

`PermissionGate` takes **one** `ApprovalPrompt`. Both the HUD and the
terminal need to be able to answer it, and the gate must never ask twice:
two prompts for one decision are two chances to answer the same question,
and the answer that arrived last would win.

So the question is routed, not duplicated:

```
                ┌───────────────────────────┐
 gate.ask() ──► │ CompositeApprovalPrompt   │
                └───────────┬───────────────┘
            HUD attached &   │   HUD absent / unhealthy /
            healthy?        │   stream closed
             yes            │            no
                │           │            │
                ▼           ▼            ▼
        HudApprovalPrompt  ──►  the terminal prompt
        (SSE permission.pending →  (_ConsoleApprovalPrompt)
         POST answer)
```

**The rules this class exists to enforce:**

1. Exactly one prompt is live at a time.
2. A HUD that disconnects mid-prompt resolves the ask as a **denial** —
   the same thing a timeout does. A disconnected panel can never turn an
   unanswered question into consent.
3. The gate's timeout, tier rules and preference handling are untouched.
   The composite only routes the question; it never decides.

**The question's name.** The gate mints the id of every question it asks
and passes it in (D35). The HUD uses that id as the card's id, and the
decision carries the same id, so a surface removes exactly the card that
was answered. The composite never renames a question.

**Voice is not an approval channel.** There is no path from a transcript to
an answer here, and there is deliberately no hook that would let one be
added.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol

from ..core.models import PermissionTier
from .gate import ApprovalPrompt

logger = logging.getLogger("casper.permissions.composite")


@dataclass(slots=True)
class PendingPrompt:
    """One outstanding question.

    The `future` is what the gate is awaiting. It is resolved exactly
    once, by an answer, by the timeout, or by a disconnect — never twice.
    """

    prompt_id: str
    tool: str
    tier: PermissionTier
    detail: str
    arguments: dict[str, Any]
    request_id: str = ""
    future: asyncio.Future[bool] = field(default_factory=asyncio.Future)

    def resolve(self, allowed: bool) -> bool:
        """Resolve the question, once.

        A second attempt is ignored: the first answer is the answer, and a
        late answer must not overturn a decision that has already been
        made.
        """
        if self.future.done():
            return False
        self.future.set_result(allowed)
        return True

    def to_dict(self) -> dict[str, Any]:
        """The prompt as plain data, for a surface to render."""
        return {
            "prompt_id": self.prompt_id,
            "tool": self.tool,
            "tier": self.tier.value,
            "detail": self.detail,
            "arguments": self.arguments,
            "request_id": self.request_id or None,
            "surface": "hud",
        }


class HudApprovalPrompt:
    """Delivers a question to the HUD, and waits for its answer.

    The HUD is reached over the core's event stream: the question goes out
    as a `permission.pending` event, and the answer comes back as a POST to
    the local API, which calls `answer()`.
    """

    def __init__(
        self,
        publish: Callable[[str, dict[str, Any], str], None],
    ) -> None:
        """Bind the prompt to the event bus.

        `publish` is called as `publish(event_type, data, request_id)`.

        The prompt starts **unhealthy**, because a prompt with no panel
        attached is not a surface the owner can answer on. The HUD server
        marks it healthy when a browser connects and unhealthy when that
        browser goes away. Until then the question belongs to the terminal,
        so the owner is never left with a question nobody can see.
        """
        self._publish = publish
        self._pending: dict[str, PendingPrompt] = {}
        self._counter = 0
        self._healthy = False

    def set_healthy(self, healthy: bool) -> None:
        """Record whether the HUD can be reached.

        An unhealthy HUD is treated as an absent one: the question goes to
        the terminal instead.
        """
        self._healthy = healthy

    @property
    def healthy(self) -> bool:
        """Whether the HUD is attached and reachable."""
        return self._healthy

    @property
    def pending(self) -> dict[str, PendingPrompt]:
        """The questions that are waiting for an answer."""
        return dict(self._pending)

    def new_prompt_id(self) -> str:
        """A fresh identifier for a question.

        The gate names every question it asks, and passes the name in.
        This is only for a question asked outside the gate — the server's
        own snapshot, or a test that drives the prompt directly.
        """
        self._counter += 1
        return f"p-{self._counter}"

    async def ask(
        self, tool: str, tier: PermissionTier, detail: str
    ) -> bool:
        """Ask the HUD, and wait for its answer.

        This is the plain `ApprovalPrompt` form, without the arguments.
        """
        return await self.ask_with_context(tool, tier, detail, {}, "")

    async def ask_with_context(
        self,
        tool: str,
        tier: PermissionTier,
        detail: str,
        arguments: dict[str, Any],
        request_id: str,
        prompt_id: str = "",
    ) -> bool:
        """Ask the HUD with the full context of the decision.

        The arguments are the ones the gate already redacted, so a payload
        — the content a file is written with — is masked here exactly as it
        is in the audit log.

        `prompt_id` is the name the gate gave the question. The HUD uses
        it as the id of the card it shows, and the decision carries the
        same id, so the HUD removes exactly the card that was answered.
        """
        if not self._healthy:
            # An unhealthy HUD is an absent one: the composite asks the
            # terminal instead, and the terminal announces the question
            # itself. There is nothing for this prompt to announce.
            return False

        prompt_id = prompt_id or self.new_prompt_id()
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        pending = PendingPrompt(
            prompt_id=prompt_id,
            tool=tool,
            tier=tier,
            detail=detail,
            arguments=dict(arguments),
            request_id=request_id,
            future=future,
        )
        self._pending[prompt_id] = pending
        self._publish("permission.pending", pending.to_dict(), pending.request_id)
        try:
            return await future
        finally:
            self._pending.pop(prompt_id, None)

    def answer(self, prompt_id: str, allowed: bool) -> bool:
        """Answer an outstanding question.

        Returns whether there was a question to answer. An answer to a
        prompt that has already been resolved — timed out, or answered —
        is refused, so a late click cannot reopen a decision.
        """
        pending = self._pending.get(prompt_id)
        if pending is None:
            return False
        return pending.resolve(allowed)

    def deny_all(self) -> int:
        """Deny every outstanding question. Used when the HUD disconnects.

        A disconnect is a denial for exactly the reason a timeout is: the
        question was never answered, and an unanswered question is not
        consent.
        """
        count = 0
        for pending in list(self._pending.values()):
            if pending.resolve(False):
                count += 1
        if count:
            logger.info(
                "the HUD disconnected, so its pending questions were denied",
                extra={"context": {"prompts": count}},
            )
        self._pending.clear()
        return count


class CompositeApprovalPrompt:
    """Routes one question to exactly one surface.

    The HUD is asked when it is attached and healthy. Otherwise the
    terminal is asked. The terminal is never asked in parallel with the
    HUD: two prompts for one decision is two chances to answer the same
    question.
    """

    def __init__(
        self,
        hud: HudApprovalPrompt | None = None,
        terminal: ApprovalPrompt | None = None,
        *,
        publish: Callable[[str, dict[str, Any], str], None] | None = None,
    ) -> None:
        """Bind the composite to the surfaces that can answer a question.

        `publish` is the event bus, used to announce that a question is
        outstanding. It is optional: without it the question is still put
        to the right surface, it is just not visible to anything else.
        """
        self._hud = hud
        self._terminal = terminal
        self._publish_fn = publish

    @property
    def hud(self) -> HudApprovalPrompt | None:
        """The HUD prompt, when there is one."""
        return self._hud

    def set_hud_healthy(self, healthy: bool) -> None:
        """Record whether the HUD can be reached."""
        if self._hud is not None:
            self._hud.set_healthy(healthy)

    def _publish(
        self, type: str, data: dict[str, Any], request_id: str = ""
    ) -> None:
        """Announce on the bus, if one is attached.

        A bus that is full or broken must never stop a decision: the
        decision is the security-relevant part, and the announcement is
        only reporting. A failure here is logged and swallowed.
        """
        if self._publish_fn is None:
            return
        try:
            self._publish_fn(type, data, request_id)
        except Exception as exc:  # pragma: no cover - the bus never raises
            logger.warning(
                "the event bus refused a permission event",
                extra={"context": {"type": type, "error": str(exc)}},
            )

    async def ask(
        self, tool: str, tier: PermissionTier, detail: str
    ) -> bool:
        """Ask one surface, and return its answer.

        A failure to reach either surface is a denial. The prompt never
        answers "yes" on the owner's behalf.
        """
        return await self.ask_with_context(tool, tier, detail, {}, "")

    async def ask_with_context(
        self,
        tool: str,
        tier: PermissionTier,
        detail: str,
        arguments: dict[str, Any],
        request_id: str,
        prompt_id: str = "",
    ) -> bool:
        """Ask one surface, with the decision's full context.

        The HUD is preferred when it is attached and healthy. The terminal
        takes over when it is not.

        The outstanding question is announced on the bus before it is put,
        so that anything watching — the voice notice, a passive monitor —
        learns that the owner is being asked something, whichever surface
        is actually being asked. The HUD's own `permission.pending` carries
        the prompt id it needs to answer, so this announcement is not
        emitted when the HUD is the surface doing the asking.
        """
        if self._hud is not None and self._hud.healthy:
            try:
                return await self._hud.ask_with_context(
                    tool, tier, detail, arguments, request_id, prompt_id
                )
            except Exception as exc:
                # The HUD failed mid-question. That is a denial, and the
                # terminal is not asked as well — one question, one answer.
                logger.warning(
                    "the HUD could not be asked, so the tool was not run",
                    extra={"context": {"tool": tool, "error": str(exc)}},
                )
                return False

        if self._terminal is None:
            return False
        self._publish(
            "permission.pending",
            {
                "tool": tool,
                "tier": tier.value,
                "detail": detail,
                "arguments": dict(arguments),
                "request_id": request_id or None,
                "surface": "terminal",
            },
            request_id,
        )
        try:
            return await self._terminal.ask(tool, tier, detail)
        except Exception as exc:
            logger.warning(
                "the terminal could not be asked, so the tool was not run",
                extra={"context": {"tool": tool, "error": str(exc)}},
            )
            return False


class TerminalApprovalPrompt:
    """The terminal prompt, wrapped so it can be swapped out in a test.

    This exists so the CLI's own prompt can be handed to the composite
    without the composite importing the CLI.
    """

    def __init__(
        self, ask: Callable[[str, PermissionTier, str], Awaitable[bool]]
    ) -> None:
        self._ask = ask

    async def ask(
        self, tool: str, tier: PermissionTier, detail: str
    ) -> bool:
        """Ask the terminal."""
        return await self._ask(tool, tier, detail)


__all__ = [
    "CompositeApprovalPrompt",
    "HudApprovalPrompt",
    "PendingPrompt",
    "TerminalApprovalPrompt",
]
