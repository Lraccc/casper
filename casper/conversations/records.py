"""The persisted shapes of the conversation subsystem.

Two records, and they are deliberately small:

* `ConversationRecord` — a conversation's identity and metadata: its id, a
  title, where it came from, when it started, and when it was last used.
* `StoredMessage` — one message in a conversation: its role, its text, and
  when it was said.

**What a conversation is not.** It is not a memory. A conversation holds *what
was said*; the memory store holds *what is known* (ARCHITECTURE.md §3.7).
A transcript is never written to the memory store, and a memory is never
written into a transcript. They are separate stores with different lifecycles,
and the difference is the whole point of keeping them apart.

**Ordering.** A message carries a `sequence` number that is assigned by the
store when the message is written. Ordering is therefore a property of the
storage, not of the order the caller happened to insert in — which is what
makes a restored conversation read back in the order it was actually said.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from ..core.models import Message, Role, new_id, utcnow


@dataclass(frozen=True, slots=True)
class ConversationRecord:
    """One conversation's metadata.

    * `conversation_id` — stable identifier, so a conversation can be listed,
      switched to and deleted without relying on its title matching.
    * `title` — a short label the owner can read in a list. It is derived from
      the first thing said in the conversation, and can be changed later.
    * `source` — where the conversation came from: `text`, `voice` or `agent`.
      Conversations from different sources are separate conversations, and
      their histories are never mixed.
    * `started_at` / `updated_at` — when the conversation began and when it
      was last used. The most recently updated conversation is the one a
      session resumes.
    """

    conversation_id: str = field(default_factory=new_id)
    title: str = ""
    source: str = "text"
    started_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        if not self.source.strip():
            raise ValueError("a conversation needs a source")

    def with_changes(self, **changes: object) -> ConversationRecord:
        """A copy with the given fields replaced and `updated_at` refreshed."""
        from dataclasses import replace

        return replace(self, updated_at=utcnow(), **changes)

    def summary(self) -> str:
        """A one-line description for the CLI and the logs."""
        title = self.title or "(untitled)"
        return f"[{self.conversation_id}] {title} ({self.source})"


@dataclass(frozen=True, slots=True)
class StoredMessage:
    """One message in a conversation.

    * `conversation_id` — the conversation this message belongs to. Every
      message names its conversation, so a read can never mix two of them.
    * `sequence` — the message's position in the conversation, assigned by the
      store at write time.
    * `role` — who said it: `user`, `assistant` or `system`.
    * `content` — the text.
    * `tool_call_id` — the tool call this message answers, for a tool-role
      message. The OpenAI protocol pairs a tool result with the request that
      made it, and a restored conversation has to keep that pairing or the
      next request carries an orphaned tool message.
    * `request_id` — the request the message belongs to. Empty for a message
      that was not part of a request (a restored turn, say). It is the
      correlation id every event carries, and it is what lets a surface tell
      that the turn it kept locally is the turn the snapshot now holds.
    * `created_at` — when it was said.
    """

    conversation_id: str
    content: str
    role: str = Role.USER.value
    sequence: int = 0
    created_at: datetime = field(default_factory=utcnow)
    tool_call_id: str = ""
    request_id: str = ""

    def __post_init__(self) -> None:
        if not self.conversation_id.strip():
            raise ValueError("a message needs a conversation")
        if not self.content.strip():
            raise ValueError("a message needs content")

    def to_message(self) -> Message:
        """The core `Message` this record stands for."""
        return Message(
            role=Role(self.role),
            content=self.content,
            timestamp=self.created_at,
            tool_call_id=self.tool_call_id,
            request_id=self.request_id,
        )

    @classmethod
    def from_message(
        cls,
        message: Message,
        conversation_id: str,
        *,
        sequence: int = 0,
        request_id: str = "",
    ) -> StoredMessage:
        """The record for a core `Message`.

        `request_id` overrides the message's own. It is empty by default, so
        a message that already knows its request keeps it.
        """
        return StoredMessage(
            conversation_id=conversation_id,
            content=message.content,
            role=message.role.value,
            sequence=sequence,
            created_at=message.timestamp,
            tool_call_id=message.tool_call_id,
            request_id=request_id or message.request_id,
        )


__all__ = ["ConversationRecord", "StoredMessage"]
