"""The conversation store contract.

The storage implementation is replaceable: the manager talks to this
`Protocol`, not to SQLite. Swapping the store is a matter of implementing
these methods and passing it to `ConversationManager` — the CLI and the
conversation engine are unaffected.

The contract is synchronous, for the same reason the memory store's is: it is
a local file, the operations are fast, and the callers are the CLI
(synchronous) and the conversation engine (async, but doing a few
milliseconds of local I/O inside an async function is cheaper than the
machinery an async store would need).

**Isolation is part of the contract.** Every method that reads or writes
messages takes a `conversation_id`. There is deliberately no "give me every
message" method, because one would be the obvious way to mix two
conversations together.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .records import ConversationRecord, StoredMessage


@runtime_checkable
class ConversationStore(Protocol):
    """Durable storage for conversations and their messages."""

    def add_conversation(self, record: ConversationRecord) -> ConversationRecord: ...

    def get_conversation(self, conversation_id: str) -> ConversationRecord | None: ...

    def list_conversations(self, *, limit: int | None = None) -> list[ConversationRecord]:
        """Every conversation, most recently updated first."""
        ...

    def update_conversation(self, record: ConversationRecord) -> bool: ...

    def delete_conversation(self, conversation_id: str) -> bool:
        """Delete a conversation and all of its messages. Returns whether it was there."""
        ...

    def add_message(self, message: StoredMessage) -> StoredMessage:
        """Store a message, assigning its sequence. Returns the stored message."""
        ...

    def messages(self, conversation_id: str) -> list[StoredMessage]:
        """A conversation's messages, oldest first."""
        ...

    def clear_messages(self, conversation_id: str) -> int:
        """Delete a conversation's messages, keeping the conversation itself.

        Returns how many were deleted.
        """
        ...

    def close(self) -> None:
        """Release the store's resources."""
        ...


__all__ = ["ConversationStore"]
