"""The conversation layer.

The engine and CASPER's system prompt. It sits between the interaction layer
(the CLI today, the UI and voice later) and the provider boundary, and depends
on nothing above it.
"""

from .engine import ConversationEngine
from .prompt import SYSTEM_PROMPT

__all__ = ["ConversationEngine", "SYSTEM_PROMPT"]
