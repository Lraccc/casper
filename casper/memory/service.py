"""The memory service: every memory operation, in one place.

The service is the memory subsystem's public face. It owns the write policy
(the rules about *when* something is remembered) and the duplicate policy; the
store owns only persistence; the CLI owns only presentation.

Nothing here knows about the CLI, the provider, or the conversation engine —
the operations are callable from anywhere, and the conversation engine reaches
them through the `MemoryService` interface it needs.

**Write policy for this milestone.** A memory is written when the owner
explicitly asks for it. Automatic extraction is designed for — the policy has
a seam for it — but it is *not* enabled: personal information is never
persisted without an explicit instruction.

**Duplicate policy.** A memory that says the same thing as an existing one is
not written twice. The service returns the existing record and says so, rather
than silently overwriting it: the owner never loses a memory they can see.
"""

from __future__ import annotations

import logging
from typing import Protocol, runtime_checkable

from ..core.errors import StorageError
from .policy import contains_credentials
from .records import MemoryCategory, MemoryRecord, MemorySource
from .retrieval import ScoredMemory, rank
from .store import MemoryStore

logger = logging.getLogger("casper.memory.service")

#: The fields of a memory that may be changed after it is written.
UPDATABLE_FIELDS = frozenset(
    {
        "content",
        "category",
        "tags",
        "importance",
        "confidence",
        "verified",
        "reason",
    }
)


def _check_updatable(changes: dict[str, object]) -> None:
    """Reject a change to a field that must not be rewritten."""
    unknown = set(changes) - UPDATABLE_FIELDS
    if unknown:
        raise ValueError(
            f"cannot change {', '.join(sorted(unknown))}; "
            f"a memory can change {', '.join(sorted(UPDATABLE_FIELDS))}"
        )


@runtime_checkable
class MemoryService(Protocol):
    """What the conversation engine needs from the memory subsystem.

    The engine depends on this interface, not on the implementation, so the
    storage technology can change without touching the engine.
    """

    def remember(
        self,
        content: str,
        *,
        category: str = MemoryCategory.GENERAL.value,
        source: str = MemorySource.EXPLICIT.value,
        tags: tuple[str, ...] = (),
        importance: float | None = None,
        confidence: float | None = None,
        verified: bool | None = None,
        reason: str | None = None,
    ) -> MemoryRecord: ...

    def recall(self, item_id: str) -> MemoryRecord | None: ...

    def search(self, query: str, *, limit: int | None = None) -> list[ScoredMemory]: ...

    def forget(self, item_id: str) -> bool: ...

    def list_all(self) -> list[MemoryRecord]: ...

    def clear(self) -> int: ...


class MemoryManager:
    """The default `MemoryService`: a write policy over a `MemoryStore`."""

    def __init__(self, store: MemoryStore) -> None:
        self._store = store

    @property
    def store(self) -> MemoryStore:
        """The underlying store."""
        return self._store

    # -- writes ------------------------------------------------------------

    def remember(
        self,
        content: str,
        *,
        category: str = MemoryCategory.GENERAL.value,
        source: str = MemorySource.EXPLICIT.value,
        tags: tuple[str, ...] = (),
        importance: float | None = None,
        confidence: float | None = None,
        verified: bool | None = None,
        reason: str | None = None,
    ) -> MemoryRecord:
        """Store a memory, or return the existing one if it is a duplicate.

        The reason a memory was written is recorded on the record itself, so
        the owner can see it later — the Phase 4 requirement is that every
        entry shows why it exists.
        """
        text = content.strip()
        if not text:
            raise ValueError("a memory needs content")
        if contains_credentials(text):
            raise ValueError(
                "this looks like a credential or secret; CASPER does not store those"
            )

        existing = self._find_duplicate(text)
        if existing is not None:
            logger.info(
                "memory not written: a duplicate already exists",
                extra={"context": {"item_id": existing.item_id}},
            )
            return existing

        record = MemoryRecord(
            content=text,
            category=category,
            source=source,
            tags=tuple(tags),
            importance=importance,
            confidence=confidence,
            verified=verified,
            reason=reason or "the owner asked for it to be remembered",
        )
        stored = self._store.add(record)
        logger.info(
            "memory stored",
            extra={
                "context": {
                    "item_id": stored.item_id,
                    "category": stored.category,
                    "source": stored.source,
                }
            },
        )
        return stored

    def update(self, item_id: str, **changes: object) -> MemoryRecord:
        """Change a stored memory. Only the given fields are changed.

        A memory that is updated is not silently overwritten: the update
        replaces the content of an entry the owner can see, under the same id,
        and the timestamp records when it changed.
        """
        record = self.recall(item_id)
        if record is None:
            raise StorageError(
                f"no memory with the id {item_id!r}",
                hint="list the memories to see the available ids",
            )
        _check_updatable(changes)
        updated = record.with_changes(**changes)  # type: ignore[arg-type]
        if not self._store.update(updated):
            raise StorageError(
                f"the memory {item_id!r} could not be updated",
                hint="the store may have changed underneath; list and retry",
            )
        logger.info(
            "memory updated",
            extra={"context": {"item_id": item_id, "fields": sorted(changes)}},
        )
        return updated

    def edit(self, item_id: str, changes: dict[str, object]) -> MemoryRecord:
        """Change a stored memory, given the changes as a mapping.

        `update` takes keyword arguments, so it cannot express a change to the
        `item_id` field — the signature would reject it before the policy
        could. This form takes the changes as a dict and applies the same rule.
        """
        _check_updatable(changes)
        return self.update(item_id, **changes)

    def forget(self, item_id: str) -> bool:
        """Delete one memory. Returns whether it was there."""
        deleted = self._store.delete(item_id)
        logger.info(
            "memory deleted" if deleted else "memory not found",
            extra={"context": {"item_id": item_id, "deleted": deleted}},
        )
        return deleted

    def clear(self) -> int:
        """Delete every memory. Returns how many were deleted.

        The confirmation is the caller's business: the CLI asks, the service
        obeys. The service is what the CLI calls once the owner has confirmed.
        """
        count = self._store.clear()
        logger.warning("memory store cleared", extra={"context": {"deleted": count}})
        return count

    # -- reads -------------------------------------------------------------

    def recall(self, item_id: str) -> MemoryRecord | None:
        """One memory by id, or `None`."""
        return self._store.get(item_id)

    def search(self, query: str, *, limit: int | None = None) -> list[ScoredMemory]:
        """The memories that match `query`, best first.

        An empty query matches nothing: with no terms there is no signal, and
        returning everything would be a prompt dump.
        """
        return rank(self._store.all(), query, limit=limit)

    def list_all(self) -> list[MemoryRecord]:
        """Every memory, newest first."""
        return self._store.all()

    # -- internals ---------------------------------------------------------

    def _find_duplicate(self, content: str) -> MemoryRecord | None:
        """An existing memory that says the same thing, if there is one."""
        for record in self._store.all():
            if record.matches(content):
                return record
        return None


__all__ = ["MemoryManager", "MemoryService"]
