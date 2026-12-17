"""The SQLite conversation store.

Storage technology and why (ARCHITECTURE.md §10.7, D13):

* **SQLite**, through the standard library's `sqlite3`. No new dependency, one
  file on disk, transactional writes, and — the deciding factor — the owner can
  open it with any SQLite tool and read exactly what is stored. The Phase 4
  requirement is that conversations are inspectable and exportable, never an
  opaque store.
* **One file, separate from the memory store.** Conversations live in
  `conversations.db` and memories in `memory.db`. They are separate stores
  with different lifecycles (ARCHITECTURE.md §3.7): a transcript is never
  written into the memory store, and a memory is never written into a
  transcript. Two files also means one can be inspected, backed up or deleted
  without touching the other.
* **Two tables, plain columns.** No ORM, no migration framework: the schema
  is two `CREATE TABLE IF NOT EXISTS` statements.

**Ordering.** `messages.sequence` is assigned by the store at write time, in
one transaction per message. Ordering is therefore a property of the storage
rather than of the order the caller happened to insert in, and a restored
conversation reads back in the order it was actually said.

**Failure behaviour.** A corrupt database is moved aside and the store starts
empty, rather than crashing CASPER (ARCHITECTURE.md §7: "Memory store corrupt
— degrade to an empty store and back up the corrupt file. Do not crash.").
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from ..core.errors import StorageError
from .records import ConversationRecord, StoredMessage

logger = logging.getLogger("casper.conversations.sqlite_store")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    conversation_id TEXT PRIMARY KEY,
    title           TEXT NOT NULL DEFAULT '',
    source          TEXT NOT NULL,
    started_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    conversation_id TEXT NOT NULL,
    sequence        INTEGER NOT NULL,
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    tool_call_id    TEXT NOT NULL DEFAULT '',
    request_id      TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (conversation_id, sequence),
    FOREIGN KEY (conversation_id) REFERENCES conversations (conversation_id)
                ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS messages_by_conversation
    ON messages (conversation_id, sequence);
"""


def _to_timestamp(value: datetime) -> str:
    return value.isoformat()


def _from_timestamp(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:  # pragma: no cover - only on a hand-edited file
        raise StorageError(
            f"the conversation store holds an unreadable timestamp: {value!r}",
            hint="the store may need to be reset",
        ) from exc


class SQLiteConversationStore:
    """Conversations and their messages in a local SQLite file."""

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = self._connect()

    @property
    def path(self) -> Path:
        """Where the store lives on disk."""
        return self._path

    def _connect(self, *, recovering: bool = False) -> sqlite3.Connection:
        try:
            connection = sqlite3.connect(self._path)
        except sqlite3.Error as exc:
            raise StorageError(
                f"could not open the conversation store at {self._path}: {exc}",
                hint="check the path and the file permissions",
            ) from exc
        connection.row_factory = sqlite3.Row
        # Foreign keys are off by default in SQLite; without this the cascade
        # that removes a conversation's messages would silently not happen.
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            connection.executescript(_SCHEMA)
            connection.commit()
            self._add_missing_columns(connection)
            connection.commit()
        except sqlite3.DatabaseError as exc:
            # The connection holds the file open, so it has to be closed before
            # the corrupt file can be moved aside.
            connection.close()
            if recovering:
                raise StorageError(
                    f"the conversation store at {self._path} is corrupt: {exc}",
                    hint="move the file aside and restart CASPER",
                ) from exc
            self._quarantine(exc)
            return self._connect(recovering=True)
        return connection

    def _add_missing_columns(self, connection: sqlite3.Connection) -> None:
        """Add a column to an existing table, if it is not there yet.

        `CREATE TABLE IF NOT EXISTS` does not touch a table that already
        exists, so a store written before a column was added would fail on
        every insert. Adding the column is the whole migration: there is one
        table and the new columns.
        """
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(messages)").fetchall()
        }
        if "tool_call_id" not in columns:
            connection.execute(
                "ALTER TABLE messages ADD COLUMN tool_call_id TEXT NOT NULL DEFAULT ''"
            )
        if "request_id" not in columns:
            connection.execute(
                "ALTER TABLE messages ADD COLUMN request_id TEXT NOT NULL DEFAULT ''"
            )

    def _quarantine(self, exc: Exception) -> None:
        """Move a corrupt store aside so CASPER can start with an empty one.

        The corrupt file is kept, not deleted: it may still hold something the
        owner wants, and the next step is for them to look at it.
        """
        backup = self._path.with_suffix(self._path.suffix + ".corrupt")
        logger.error(
            "the conversation store is corrupt; starting with an empty store",
            extra={
                "context": {
                    "path": str(self._path),
                    "backup": str(backup),
                    "error": str(exc),
                }
            },
        )
        try:
            if self._path.exists():
                self._path.replace(backup)
        except OSError:  # pragma: no cover - depends on the filesystem
            logger.warning(
                "could not move the corrupt conversation store aside",
                extra={"context": {"path": str(self._path)}},
            )

    def close(self) -> None:
        """Close the database connection."""
        try:
            self._connection.close()
        except sqlite3.Error:  # pragma: no cover - depends on the filesystem
            pass

    # -- conversations ------------------------------------------------------

    def add_conversation(self, record: ConversationRecord) -> ConversationRecord:
        """Store a conversation. Fails loudly if the id already exists."""
        try:
            with self._connection:
                self._connection.execute(
                    "INSERT INTO conversations ("
                    "conversation_id, title, source, started_at, updated_at"
                    ") VALUES (?, ?, ?, ?, ?)",
                    (
                        record.conversation_id,
                        record.title,
                        record.source,
                        _to_timestamp(record.started_at),
                        _to_timestamp(record.updated_at),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise StorageError(
                f"a conversation with the id {record.conversation_id!r} already exists",
                hint="use a fresh id, or update the existing conversation",
            ) from exc
        except sqlite3.Error as exc:
            raise StorageError(
                f"could not store the conversation: {exc}",
                hint="check the conversation store path and permissions",
            ) from exc
        return record

    def get_conversation(self, conversation_id: str) -> ConversationRecord | None:
        """One conversation by id, or `None`."""
        try:
            row = self._connection.execute(
                "SELECT * FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"could not read the conversation store: {exc}") from exc
        return None if row is None else self._to_conversation(row)

    def list_conversations(
        self, *, limit: int | None = None
    ) -> list[ConversationRecord]:
        """Every conversation, most recently updated first.

        `rowid` breaks the tie: two conversations written within the same
        microsecond have the same timestamp, and the rowid — which follows
        insertion order — makes the result deterministic. The newest row is
        the one inserted last.
        """
        try:
            rows = self._connection.execute(
                "SELECT * FROM conversations "
                "ORDER BY updated_at DESC, started_at DESC, rowid DESC"
            ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"could not read the conversation store: {exc}") from exc
        records = [self._to_conversation(row) for row in rows]
        if limit is not None and limit > 0:
            records = records[:limit]
        return records

    def update_conversation(self, record: ConversationRecord) -> bool:
        """Replace a stored conversation. Returns whether it was there."""
        try:
            with self._connection:
                cursor = self._connection.execute(
                    "UPDATE conversations SET title = ?, source = ?, "
                    "updated_at = ? WHERE conversation_id = ?",
                    (
                        record.title,
                        record.source,
                        _to_timestamp(record.updated_at),
                        record.conversation_id,
                    ),
                )
        except sqlite3.Error as exc:
            raise StorageError(
                f"could not update the conversation: {exc}",
                hint="check the conversation store path and permissions",
            ) from exc
        return cursor.rowcount > 0

    def delete_conversation(self, conversation_id: str) -> bool:
        """Delete a conversation and all of its messages.

        The messages go with it: the foreign key cascade removes them, so no
        orphaned message can be left behind for a conversation that no longer
        exists.
        """
        try:
            with self._connection:
                cursor = self._connection.execute(
                    "DELETE FROM conversations WHERE conversation_id = ?",
                    (conversation_id,),
                )
        except sqlite3.Error as exc:
            raise StorageError(
                f"could not delete the conversation: {exc}",
                hint="check the conversation store path and permissions",
            ) from exc
        return cursor.rowcount > 0

    # -- messages -----------------------------------------------------------

    def add_message(self, message: StoredMessage) -> StoredMessage:
        """Store a message, assigning its sequence within the conversation.

        The sequence is the next free number for that conversation, assigned
        in the same transaction as the insert. Two conversations have separate
        sequences, so their messages can never be confused for one another's.
        """
        try:
            with self._connection:
                row = self._connection.execute(
                    "SELECT COALESCE(MAX(sequence), -1) + 1 FROM messages "
                    "WHERE conversation_id = ?",
                    (message.conversation_id,),
                ).fetchone()
                sequence = int(row[0])
                stored = StoredMessage(
                    conversation_id=message.conversation_id,
                    content=message.content,
                    role=message.role,
                    sequence=sequence,
                    created_at=message.created_at,
                    tool_call_id=message.tool_call_id,
                    request_id=message.request_id,
                )
                self._connection.execute(
                    "INSERT INTO messages ("
                    "conversation_id, sequence, role, content, created_at,"
                    " tool_call_id, request_id"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        stored.conversation_id,
                        stored.sequence,
                        stored.role,
                        stored.content,
                        _to_timestamp(stored.created_at),
                        stored.tool_call_id,
                        stored.request_id,
                    ),
                )
        except sqlite3.Error as exc:
            raise StorageError(
                f"could not store the message: {exc}",
                hint="check the conversation store path and permissions",
            ) from exc
        return stored

    def messages(self, conversation_id: str) -> list[StoredMessage]:
        """A conversation's messages, oldest first."""
        try:
            rows = self._connection.execute(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY sequence ASC",
                (conversation_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"could not read the conversation store: {exc}") from exc
        return [self._to_message(row) for row in rows]

    def clear_messages(self, conversation_id: str) -> int:
        """Delete a conversation's messages, keeping the conversation itself.

        The conversation stays in the list, so `/clear` empties the thread
        without losing the conversation's identity. The sequence restarts
        from zero: the old messages are gone, so the numbers are free, and
        the sequence is a storage detail rather than something the owner
        sees.
        """
        try:
            with self._connection:
                cursor = self._connection.execute(
                    "DELETE FROM messages WHERE conversation_id = ?",
                    (conversation_id,),
                )
        except sqlite3.Error as exc:
            raise StorageError(
                f"could not clear the conversation: {exc}",
                hint="check the conversation store path and permissions",
            ) from exc
        return cursor.rowcount

    # -- mapping -----------------------------------------------------------

    def _to_conversation(self, row: sqlite3.Row) -> ConversationRecord:
        return ConversationRecord(
            conversation_id=row["conversation_id"],
            title=row["title"],
            source=row["source"],
            started_at=_from_timestamp(row["started_at"]),
            updated_at=_from_timestamp(row["updated_at"]),
        )

    def _to_message(self, row: sqlite3.Row) -> StoredMessage:
        return StoredMessage(
            conversation_id=row["conversation_id"],
            sequence=int(row["sequence"]),
            role=row["role"],
            content=row["content"],
            created_at=_from_timestamp(row["created_at"]),
            tool_call_id=row["tool_call_id"] if "tool_call_id" in row.keys() else "",
            request_id=row["request_id"] if "request_id" in row.keys() else "",
        )


__all__ = ["SQLiteConversationStore"]
