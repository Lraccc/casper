"""A documented approximation of token usage.

The provider's streaming API does not report token counts, and no tokenizer for
the configured models is available offline. Counting is therefore an
*estimate*, and it is named and documented as one everywhere it is used: it
guards against sending a request that is obviously too large; it does not
measure the provider's own accounting.

The rule: roughly four characters per token, plus a small fixed overhead per
message for the role and the framing the provider adds around it.
"""

from __future__ import annotations

from typing import Iterable

from .models import Message

#: Characters per token, the usual rule of thumb for English text.
CHARS_PER_TOKEN = 4

#: The per-message overhead: role, separators, and framing.
MESSAGE_OVERHEAD_TOKENS = 4


def estimate_text_tokens(text: str) -> int:
    """An approximate token count for a piece of text.

    An approximation, not a measurement. The name says so, and the callers
    that depend on it say so too.
    """
    if not text:
        return 0
    return (len(text) + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN


def estimate_message_tokens(message: Message) -> int:
    """An approximate token count for one message."""
    return estimate_text_tokens(message.content) + MESSAGE_OVERHEAD_TOKENS


def estimate_tokens(messages: Iterable[Message]) -> int:
    """An approximate token count for a list of messages."""
    return sum(estimate_message_tokens(message) for message in messages)


__all__ = [
    "CHARS_PER_TOKEN",
    "MESSAGE_OVERHEAD_TOKENS",
    "estimate_message_tokens",
    "estimate_text_tokens",
    "estimate_tokens",
]
