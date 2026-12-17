"""The Conversation Manager.

It owns *what was said*: the durable record of a conversation, and the way
the owner gets back to one. It sits between the interaction layer (the CLI
today, the UI and voice later) and the Conversation Engine, which still owns
the in-process conversational state.

**The separation from memory is the design.** ARCHITECTURE.md §3.7: "The
Conversation Manager holds *what was said*. Memory holds *what is known*.
They are separate stores with different lifecycles." The Manager never writes
to the memory store, and the memory service never writes to a transcript. A
turn is recorded because it happened; a memory is recorded because the owner
asked for it.

**How it hooks into the engine without the engine knowing.** The Manager does
not push messages into the engine and the engine does not push messages to
the manager. The CLI — which owns the interaction — calls `record_turn` after
a turn completes and `switch_to` when the owner changes conversation. The
engine's `replace_history` swaps the in-process history wholesale, so two
conversations can never interleave in a context window.

**A turn is recorded when it completes, not when it starts.** A failed or
interrupted request therefore leaves no half-written record: the transcript
holds questions that were answered, and nothing else.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from ..core.errors import StorageError
from ..core.models import Message
from ..memory.text import tokenize, tokens_match
from .export import to_markdown, to_plain_text
from .records import ConversationRecord, StoredMessage
from .store import ConversationStore

logger = logging.getLogger("casper.conversations.manager")

#: How many characters of the first message become the conversation's title.
TITLE_LENGTH = 60


@dataclass(frozen=True, slots=True)
class ConversationMatch:
    """A conversation that matched a search, and where the match was."""

    record: ConversationRecord
    score: float
    matched_terms: tuple[str, ...]

    def reason(self) -> str:
        """A one-line explanation of the match."""
        terms = ", ".join(self.matched_terms)
        return f"matched {terms}" if terms else "matched the title"


class ConversationManager:
    """The durable record of conversations, and the way to switch between them."""

    def __init__(self, store: ConversationStore) -> None:
        self._store = store
        self._active_id: str | None = None

    @property
    def store(self) -> ConversationStore:
        """The underlying store."""
        return self._store

    @property
    def active_id(self) -> str | None:
        """The conversation currently in use, if there is one."""
        return self._active_id

    @property
    def active(self) -> ConversationRecord | None:
        """The conversation currently in use, if there is one."""
        if self._active_id is None:
            return None
        return self._store.get_conversation(self._active_id)

    # -- lifecycle ----------------------------------------------------------

    def resume(self) -> ConversationRecord | None:
        """Make the most recently used conversation the active one.

        This is what a restart does: the session picks up the thread it was
        in. It returns `None` when there is nothing to resume, and the caller
        starts a new conversation.
        """
        conversations = self._store.list_conversations(limit=1)
        if not conversations:
            return None
        self._active_id = conversations[0].conversation_id
        logger.info(
            "conversation resumed",
            extra={"context": {"conversation_id": self._active_id}},
        )
        return conversations[0]

    def start(self, *, source: str = "text", title: str = "") -> ConversationRecord:
        """Begin a new conversation and make it the active one."""
        record = ConversationRecord(title=title.strip(), source=source)
        self._store.add_conversation(record)
        self._active_id = record.conversation_id
        logger.info(
            "conversation started",
            extra={
                "context": {
                    "conversation_id": record.conversation_id,
                    "source": record.source,
                }
            },
        )
        return record

    def ensure_active(self, *, source: str = "text") -> ConversationRecord:
        """The active conversation, starting one if there is none.

        This is what a session calls when it has no conversation yet: it
        resumes the last one, or begins a new one.
        """
        if self._active_id is not None:
            record = self.active
            if record is not None:
                return record
        resumed = self.resume()
        if resumed is not None:
            return resumed
        return self.start(source=source)

    # -- writing ------------------------------------------------------------

    def record_turn(
        self, messages: list[Message], *, request_id: str = ""
    ) -> StoredMessage | None:
        """Record the messages of a completed turn.

        The messages are appended to the active conversation in the order
        given, and each one gets the next sequence number for that
        conversation. A turn with no messages is not recorded.

        `request_id` is the correlation id of the request the turn belongs
        to. It is stored with the messages so a surface can tell that the
        turn it is showing is the turn the core recorded, rather than
        keeping a second copy of it.

        The conversation's title is set from the first thing the owner said,
        so a conversation is readable in a list without being named by hand.
        """
        record = self.ensure_active()
        stored: list[StoredMessage] = []
        for message in messages:
            if not message.content.strip():
                continue
            stored.append(
                self._store.add_message(
                    StoredMessage.from_message(
                        message, record.conversation_id, request_id=request_id
                    )
                )
            )
        if not stored:
            return None
        self._touch(record, first_user_message=stored)
        return stored[-1]

    def _touch(
        self,
        record: ConversationRecord,
        *,
        first_user_message: list[StoredMessage],
    ) -> None:
        """Refresh the conversation's timestamp and, if unset, its title."""
        changes: dict[str, object] = {}
        if not record.title:
            for message in first_user_message:
                if message.role == "user":
                    changes["title"] = self._title_for(message.content)
                    break
        updated = record.with_changes(**changes)  # with_changes refreshes updated_at
        self._store.update_conversation(updated)

    @staticmethod
    def _title_for(text: str) -> str:
        """A short title from the first thing said."""
        one_line = " ".join(text.split())
        if len(one_line) <= TITLE_LENGTH:
            return one_line
        return one_line[: TITLE_LENGTH - 1].rstrip() + "…"

    # -- reading ------------------------------------------------------------

    def list_conversations(self, *, limit: int | None = None) -> list[ConversationRecord]:
        """Every conversation, most recently updated first."""
        return self._store.list_conversations(limit=limit)

    def messages(self, conversation_id: str | None = None) -> list[StoredMessage]:
        """A conversation's messages, oldest first.

        With no id, the active conversation's messages are returned.
        """
        target = conversation_id or self._active_id
        if target is None:
            return []
        return self._store.messages(target)

    def history(self, conversation_id: str | None = None) -> list[Message]:
        """A conversation's messages as core `Message` objects.

        This is what the Conversation Engine is given when a conversation is
        switched to: the same `Message` type the engine already uses.
        """
        return [message.to_message() for message in self.messages(conversation_id)]

    def switch_to(self, conversation_id: str) -> ConversationRecord:
        """Make a conversation the active one and return its history.

        Raises `StorageError` when there is no such conversation, so a typo
        in an id is reported rather than silently starting an empty one.
        """
        record = self._store.get_conversation(conversation_id)
        if record is None:
            raise StorageError(
                f"no conversation with the id {conversation_id!r}",
                hint="list the conversations to see the available ids",
            )
        self._active_id = conversation_id
        logger.info(
            "conversation switched",
            extra={"context": {"conversation_id": conversation_id}},
        )
        return record

    def delete(self, conversation_id: str) -> bool:
        """Delete a conversation and all of its messages.

        Deleting the active conversation leaves the session without one: the
        next turn starts a fresh conversation rather than writing into a
        deleted one.
        """
        deleted = self._store.delete_conversation(conversation_id)
        if deleted and self._active_id == conversation_id:
            self._active_id = None
        logger.info(
            "conversation deleted" if deleted else "conversation not found",
            extra={"context": {"conversation_id": conversation_id, "deleted": deleted}},
        )
        return deleted

    def rename(self, conversation_id: str, title: str) -> ConversationRecord:
        """Give a conversation a title of the owner's choosing."""
        record = self._store.get_conversation(conversation_id)
        if record is None:
            raise StorageError(
                f"no conversation with the id {conversation_id!r}",
                hint="list the conversations to see the available ids",
            )
        updated = record.with_changes(title=title.strip())
        self._store.update_conversation(updated)
        return updated

    def clear(self, conversation_id: str | None = None) -> int:
        """Empty a conversation, keeping the conversation itself.

        This is what `/clear` does. The conversation stays in the list, so
        the owner can see that it was there and that it is now empty — and
        the next turn starts a fresh thread inside it.
        """
        target = conversation_id or self._active_id
        if target is None:
            return 0
        return self._store.clear_messages(target)

    # -- search -------------------------------------------------------------

    def search(self, query: str, *, limit: int | None = None) -> list[ConversationMatch]:
        """The conversations that match `query`, best first.

        The scoring is keyword-based, in the same spirit as the memory
        retrieval: a conversation whose title or messages share a word with
        the query is a better match than one that does not. A conversation
        with no matching word at all is not returned — irrelevant results are
        worse than no results.
        """
        query_tokens = tokenize(query)
        if not query_tokens:
            return []

        matches: list[ConversationMatch] = []
        for record in self._store.list_conversations():
            scored = self._score(record, query_tokens)
            if scored is not None:
                matches.append(scored)
        matches.sort(
            key=lambda item: (
                item.score,
                item.record.updated_at.timestamp(),
            ),
            reverse=True,
        )
        if limit is not None and limit > 0:
            matches = matches[:limit]
        return matches

    def _score(
        self, record: ConversationRecord, query_tokens: list[str]
    ) -> ConversationMatch | None:
        """Score one conversation against the query tokens."""
        matched: list[str] = []
        title_tokens = tokenize(record.title)
        for query_token in query_tokens:
            if any(tokens_match(query_token, token) for token in title_tokens):
                matched.append(query_token)
                continue
            for message in self._store.messages(record.conversation_id):
                if any(
                    tokens_match(query_token, token)
                    for token in tokenize(message.content)
                ):
                    matched.append(query_token)
                    break

        if not matched:
            return None
        # A title match is worth more than a match buried in a message.
        title_hits = sum(
            1
            for query_token in query_tokens
            if any(tokens_match(query_token, token) for token in title_tokens)
        )
        return ConversationMatch(
            record=record,
            score=float(len(matched)) + title_hits,
            matched_terms=tuple(matched),
        )

    # -- export -------------------------------------------------------------

    def export(
        self,
        conversation_id: str | None = None,
        *,
        fmt: str = "markdown",
    ) -> str:
        """A conversation as plain text.

        With no id, the active conversation is exported.
        """
        target = conversation_id or self._active_id
        if target is None:
            raise StorageError(
                "there is no conversation to export",
                hint="start one, or name the conversation to export",
            )
        record = self._store.get_conversation(target)
        if record is None:
            raise StorageError(
                f"no conversation with the id {target!r}",
                hint="list the conversations to see the available ids",
            )
        messages = self._store.messages(target)
        if fmt == "text":
            return to_plain_text(record, messages)
        return to_markdown(record, messages)


__all__ = ["ConversationManager", "ConversationMatch", "TITLE_LENGTH"]
