"""The memory record and its categories.

A memory record is one thing CASPER knows. The set of categories is a plain
tuple of strings, not an enum or a hardcoded table, so adding a category is a
one-word change and never a rewrite of the subsystem.

The metadata below is what the store actually needs, and the reason for each
field is in `MemoryRecord`'s docstring.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum

from ..core.models import new_id, utcnow


class MemoryCategory(StrEnum):
    """The categories CASPER ships with.

    These are conveniences, not a closed set: `MemoryRecord.category` is a
    plain string, so any new category works without touching this enum. This
    enum exists so that the built-in names are spelled consistently and so a
    caller can compare against them by name.
    """

    PREFERENCE = "user_preference"
    PERSONAL = "personal_context"
    PROJECT = "project"
    TECHNICAL = "technical_knowledge"
    DECISION = "important_decision"
    WORK = "work_context"
    GENERAL = "general_fact"


#: The built-in categories, in the order the CLI lists them.
DEFAULT_CATEGORIES: tuple[str, ...] = tuple(category.value for category in MemoryCategory)


class MemorySource(StrEnum):
    """Where a memory came from."""

    #: The owner asked for it explicitly ("remember that ...").
    EXPLICIT = "explicit"
    #: Extracted from a conversation. Not enabled in this milestone.
    EXTRACTED = "extracted"


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    """One durable thing CASPER knows.

    The fields, and why each one earns its place:

    * `item_id` — stable identifier, so a memory can be listed, updated and
      deleted without relying on its content matching.
    * `content` — the fact itself, in one plain sentence. Not a summary, not a
      vector: readable text the owner can inspect and edit by hand.
    * `category` — what kind of thing this is. A plain string, so a new
      category needs no code change.
    * `created_at` / `updated_at` — when it was written and last changed.
      Recency is part of retrieval, and the owner needs to see staleness.
    * `source` — how it got here. An explicitly requested memory and an
      automatically extracted one carry different trust, and the milestone
      policy turns on the difference.
    * `tags` — optional owner-supplied labels for grouping.
    * `importance` — optional 0..1 weight, used to break ties in retrieval.
    * `confidence` — optional 0..1 measure of how sure the content is.
      `None` means "not scored", which is different from "not sure".
    * `verified` — whether the owner has confirmed it. `False` means it was
      written but not checked; `None` means verification does not apply.
    * `reason` — why it was written. The Phase 4 requirement is that the owner
      can see *why* each entry exists.
    """

    content: str
    category: str = MemoryCategory.GENERAL.value
    item_id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)
    source: str = MemorySource.EXPLICIT.value
    tags: tuple[str, ...] = ()
    importance: float | None = None
    confidence: float | None = None
    verified: bool | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        if not self.content.strip():
            raise ValueError("a memory needs content")
        if self.importance is not None and not 0.0 <= self.importance <= 1.0:
            raise ValueError("importance must be between 0.0 and 1.0")
        if self.confidence is not None and not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0.0 and 1.0")

    def with_changes(self, **changes: object) -> MemoryRecord:
        """A copy with the given fields replaced and `updated_at` refreshed."""
        return replace(self, updated_at=utcnow(), **changes)

    def matches(self, other: str) -> bool:
        """Whether this record says the same thing as `other`.

        Used for duplicate detection. The comparison is on the normalized text,
        so "I prefer short explanations" and "i prefer short explanations."
        are the same memory, while a different preference is not.
        """
        from .text import normalize

        return normalize(self.content) == normalize(other)

    def summary(self) -> str:
        """A one-line description for the CLI and the logs."""
        return f"[{self.item_id}] ({self.category}) {self.content}"


__all__ = [
    "DEFAULT_CATEGORIES",
    "MemoryCategory",
    "MemoryRecord",
    "MemorySource",
]
