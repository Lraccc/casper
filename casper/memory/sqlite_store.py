"""The SQLite memory store.

Storage technology and why (ARCHITECTURE.md §10.7, D13):

* **SQLite**, through the standard library's `sqlite3`. No new dependency, one
  file on disk, transactional writes, and — the deciding factor — the owner can
  open it with any SQLite tool and read exactly what is stored. The Phase 4
  requirement is that memory is inspectable and exportable, never an opaque
  store.
* **One table, plain columns.** No ORM, no migration framework: the schema is
  one `CREATE TABLE IF NOT EXISTS`, and adding a column is one `ALTER TABLE`
  guarded by a check of the existing columns.
* **No embeddings, no vector index.** Semantic search is a Phase 4 decision
  point, not a default (ROADMAP.md 4.11), and keyword retrieval is what the
  current requirement justifies.

**Failure behaviour.** A corrupt database is moved aside and the store starts
empty, rather than crashing CASPER (ARCHITECTURE.md §7: "Memory store corrupt
— degrade to an empty store and back up the corrupt file. Do not crash.").
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from ..core.errors import StorageError
from .records import MemoryRecord

logger = logging.getLogger("casper.memory.sqlite_store")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    item_id    TEXT PRIMARY KEY,
    content    TEXT NOT NULL,
    category   TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    source     TEXT NOT NULL,
    tags       TEXT NOT NULL DEFAULT '[]',
    importance REAL,
    confidence REAL,
    verified   INTEGER,
    reason     TEXT
);
"""

_COLUMNS = (
    "item_id",
    "content",
    "category",
    "created_at",
    "updated_at",
    "source",
    "tags",
    "importance",
    "confidence",
    "verified",
    "reason",
)


def _to_timestamp(value: datetime) -> str:
    return value.isoformat()


def _from_timestamp(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:  # pragma: no cover - only on a hand-edited file
        raise StorageError(
            f"the memory store holds an unreadable timestamp: {value!r}",
            hint="the store may need to be reset",
        ) from exc


class SQLiteMemoryStore:
    """Memory records in a local SQLite file."""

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
                f"could not open the memory store at {self._path}: {exc}",
                hint="check the path and the file permissions",
            ) from exc
        connection.row_factory = sqlite3.Row
        try:
            connection.execute(_SCHEMA)
            connection.commit()
        except sqlite3.DatabaseError as exc:
            # The connection holds the file open, so it has to be closed before
            # the corrupt file can be moved aside.
            connection.close()
            if recovering:
                raise StorageError(
                    f"the memory store at {self._path} is corrupt: {exc}",
                    hint="move the file aside and restart CASPER",
                ) from exc
            self._quarantine(exc)
            return self._connect(recovering=True)
        return connection

    def _quarantine(self, exc: Exception) -> None:
        """Move a corrupt store aside so CASPER can start with an empty one.

        The corrupt file is kept, not deleted: it may still hold something the
        owner wants, and the next step is for them to look at it.
        """
        backup = self._path.with_suffix(self._path.suffix + ".corrupt")
        logger.error(
            "the memory store is corrupt; starting with an empty store",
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
                "could not move the corrupt memory store aside",
                extra={"context": {"path": str(self._path)}},
            )

    def close(self) -> None:
        """Close the database connection."""
        try:
            self._connection.close()
        except sqlite3.Error:  # pragma: no cover - depends on the filesystem
            pass

    # -- writes ------------------------------------------------------------

    def add(self, record: MemoryRecord) -> MemoryRecord:
        """Store a record. Fails loudly if the id already exists."""
        try:
            with self._connection:
                self._connection.execute(
                    "INSERT INTO memories ("
                    + ", ".join(_COLUMNS)
                    + ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    self._values(record),
                )
        except sqlite3.IntegrityError as exc:
            raise StorageError(
                f"a memory with the id {record.item_id!r} already exists",
                hint="use a fresh id, or update the existing memory",
            ) from exc
        except sqlite3.Error as exc:
            raise StorageError(
                f"could not store the memory: {exc}",
                hint="check the memory store path and permissions",
            ) from exc
        return record

    def update(self, record: MemoryRecord) -> bool:
        """Replace a stored record. Returns whether it was there."""
        try:
            with self._connection:
                cursor = self._connection.execute(
                    "UPDATE memories SET content = ?, category = ?, updated_at = ?, "
                    "source = ?, tags = ?, importance = ?, confidence = ?, "
                    "verified = ?, reason = ? WHERE item_id = ?",
                    (
                        record.content,
                        record.category,
                        _to_timestamp(record.updated_at),
                        record.source,
                        json.dumps(list(record.tags)),
                        record.importance,
                        record.confidence,
                        None if record.verified is None else int(record.verified),
                        record.reason,
                        record.item_id,
                    ),
                )
        except sqlite3.Error as exc:
            raise StorageError(
                f"could not update the memory: {exc}",
                hint="check the memory store path and permissions",
            ) from exc
        return cursor.rowcount > 0

    def delete(self, item_id: str) -> bool:
        """Delete one memory. Returns whether it was there."""
        try:
            with self._connection:
                cursor = self._connection.execute(
                    "DELETE FROM memories WHERE item_id = ?", (item_id,)
                )
        except sqlite3.Error as exc:
            raise StorageError(
                f"could not delete the memory: {exc}",
                hint="check the memory store path and permissions",
            ) from exc
        return cursor.rowcount > 0

    def clear(self) -> int:
        """Delete every memory. Returns how many were deleted."""
        try:
            with self._connection:
                cursor = self._connection.execute("DELETE FROM memories")
        except sqlite3.Error as exc:
            raise StorageError(
                f"could not clear the memory store: {exc}",
                hint="check the memory store path and permissions",
            ) from exc
        return cursor.rowcount

    # -- reads -------------------------------------------------------------

    def get(self, item_id: str) -> MemoryRecord | None:
        """One memory by id, or `None`."""
        try:
            row = self._connection.execute(
                "SELECT * FROM memories WHERE item_id = ?", (item_id,)
            ).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"could not read the memory store: {exc}") from exc
        return None if row is None else self._to_record(row)

    def all(self) -> list[MemoryRecord]:
        """Every memory, newest first."""
        try:
            rows = self._connection.execute(
                "SELECT * FROM memories ORDER BY updated_at DESC, created_at DESC"
            ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"could not read the memory store: {exc}") from exc
        return [self._to_record(row) for row in rows]

    # -- mapping -----------------------------------------------------------

    def _values(self, record: MemoryRecord) -> tuple:
        return (
            record.item_id,
            record.content,
            record.category,
            _to_timestamp(record.created_at),
            _to_timestamp(record.updated_at),
            record.source,
            json.dumps(list(record.tags)),
            record.importance,
            record.confidence,
            None if record.verified is None else int(record.verified),
            record.reason,
        )

    def _to_record(self, row: sqlite3.Row) -> MemoryRecord:
        try:
            tags = tuple(json.loads(row["tags"]))
        except (json.JSONDecodeError, TypeError):  # pragma: no cover - hand-edited file
            tags = ()
        verified = row["verified"]
        return MemoryRecord(
            item_id=row["item_id"],
            content=row["content"],
            category=row["category"],
            created_at=_from_timestamp(row["created_at"]),
            updated_at=_from_timestamp(row["updated_at"]),
            source=row["source"],
            tags=tags,
            importance=row["importance"],
            confidence=row["confidence"],
            verified=None if verified is None else bool(verified),
            reason=row["reason"],
        )


__all__ = ["SQLiteMemoryStore"]
