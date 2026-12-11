"""The conversation engine.

Per ARCHITECTURE.md §3.2 and §3.4, the engine owns conversational state: it
assembles the messages for a request, streams the answer from the provider,
and records the exchange.

It talks to the provider through the `Provider` abstraction
(`casper/providers/base.py`) and to nothing else — no vendor SDK, no config, no
terminal. That is what keeps it testable with a mock provider and what lets a
second provider be added without touching it.

**State rules.** These are the whole of the correctness argument:

* The system prompt is prepended to every request and is not part of the
  history — it is a standing instruction, not something said in the
  conversation.
* A user message and its answer are committed *together*, and only after the
  provider's stream has finished. A failed or interrupted request therefore
  commits nothing: the history never holds a question without an answer, and
  never holds half an answer.
* An empty answer is a failure, not a turn. It is reported, not recorded.
"""

from __future__ import annotations

import logging
import time
from typing import AsyncIterator

from ..core.errors import ProviderError
from ..core.models import Message, Role
from ..providers.base import Provider
from .prompt import SYSTEM_PROMPT

logger = logging.getLogger("casper.conversation.engine")


class ConversationEngine:
    """A conversation: ordered messages, and the provider that answers them."""

    def __init__(
        self,
        provider: Provider,
        *,
        system_prompt: str = SYSTEM_PROMPT,
        model: str | None = None,
    ) -> None:
        """Bind the engine to a provider.

        `model` is the model to ask for; `None` leaves the choice to the
        provider. `system_prompt` defaults to CASPER's own.
        """
        self._provider = provider
        self._system_prompt = system_prompt
        self._model = model
        self._history: list[Message] = []

    @property
    def history(self) -> list[Message]:
        """The conversation so far, oldest first, without the system prompt."""
        return list(self._history)

    @property
    def system_prompt(self) -> str:
        """The standing instruction prepended to every request."""
        return self._system_prompt

    def context(self, text: str) -> list[Message]:
        """The exact messages a request for `text` would be sent.

        Exposed so the caller — and the tests — can see what the model is
        actually asked, without having to intercept the provider.
        """
        if not text.strip():
            raise ValueError("a conversation turn must not be empty")
        return [
            Message(role=Role.SYSTEM, content=self._system_prompt),
            *self._history,
            Message(role=Role.USER, content=text),
        ]

    def clear(self) -> None:
        """Forget the conversation. The system prompt is not affected."""
        self._history.clear()

    async def respond(self, text: str) -> AsyncIterator[str]:
        """Stream the answer to `text`, one text delta at a time.

        The exchange is recorded only if the stream runs to completion. If the
        provider fails, or the caller stops iterating, the conversation is left
        exactly as it was.
        """
        messages = self.context(text)
        user_message = messages[-1]
        chunks: list[str] = []
        started = time.monotonic()
        logger.debug(
            "conversation turn started",
            extra={
                "context": {
                    "provider": getattr(self._provider, "name", "unknown"),
                    "model": self._model,
                    "messages": len(messages),
                }
            },
        )

        async for delta in self._provider.complete(messages, model=self._model):
            chunks.append(delta)
            yield delta

        answer = "".join(chunks)
        if not answer.strip():
            raise ProviderError(
                "the provider returned an empty answer",
                hint="try again, or check the model in config",
            )

        self._history.append(user_message)
        self._history.append(Message(role=Role.ASSISTANT, content=answer))
        logger.debug(
            "conversation turn recorded",
            extra={
                "context": {
                    "seconds": round(time.monotonic() - started, 2),
                    "characters": len(answer),
                    "messages": len(self._history),
                }
            },
        )


__all__ = ["ConversationEngine"]
