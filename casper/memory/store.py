"""The memory store contract.

The storage implementation is replaceable: the service talks to this
Protocol, not to SQLite. Swapping the store for another one is a matter of
implementing these six methods and passing it to `MemoryService` — the
conversation engine and the CLI are unaffected.

The contract is deliberately synchronous. The store is a local file, the
operations are fast, and the callers are the CLI (synchronous) and the
conversation engine (async, but doing a few milliseconds of local I/O inside
an async function is cheaper than the machinery an async store would need).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .records import MemoryRecord


@runtime_checkable
class MemoryStore(Protocol):
    """Durable storage for memory records."""

    def add(self, record: MemoryRecord) -> MemoryRecord: ...

    def get(self, item_id: str) -> MemoryRecord | None: ...

    def all(self) -> list[MemoryRecord]: ...

    def update(self, record: MemoryRecord) -> bool: ...

    def delete(self, item_id: str) -> bool: ...

    def clear(self) -> int:
        """Delete every record. Returns how many were deleted."""
        ...


__all__ = ["MemoryStore"]
