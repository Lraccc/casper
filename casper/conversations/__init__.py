"""The conversation subsystem: what was said.

Sits beside the memory subsystem, not inside it. Conversations hold the
transcript; memory holds what is known. They are separate stores with
different lifecycles, and neither writes into the other.
"""

from .export import to_markdown, to_plain_text
from .manager import ConversationManager, ConversationMatch
from .records import ConversationRecord, StoredMessage
from .sqlite_store import SQLiteConversationStore
from .store import ConversationStore

__all__ = [
    "ConversationManager",
    "ConversationMatch",
    "ConversationRecord",
    "ConversationStore",
    "SQLiteConversationStore",
    "StoredMessage",
    "to_markdown",
    "to_plain_text",
]
