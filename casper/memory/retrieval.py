"""Memory retrieval: scoring and ranking.

The strategy is deliberately simple and explainable, because ARCHITECTURE.md
§3.9 requires the owner to be able to see *why* a memory was retrieved, and a
free-model answer built on a black-box embedding store cannot answer that.

**How a memory is selected.**

1. Every memory's tokens are compared with the query's tokens. A token matches
   when it is the same word, or when one is a prefix of the other
   ("preferences" matches "prefer").
2. A match on the category name counts double — asking about a "project"
   should surface project memories first.
3. A match on a tag counts double as well.
4. Recency breaks ties: the more recently updated a memory is, the slightly
   higher it ranks.
5. The memory's `importance` — when the owner set one — adds a final nudge.

**What is excluded.** A memory with no matching token at all is not returned,
however important it is. That is the difference between a memory system and a
prompt dump: irrelevant context is worse than no context.

**No embeddings.** Semantic search is a Phase 4 decision point
(ROADMAP.md 4.11), not a default, and the current requirement is met by
keyword retrieval.
"""

from __future__ import annotations

from dataclasses import dataclass

from .records import MemoryRecord
from .text import tokenize, tokens_match

#: How much a category-name match is worth, against a plain word match.
CATEGORY_WEIGHT = 2.0
#: How much a tag match is worth, against a plain word match.
TAG_WEIGHT = 2.0
#: How much recency contributes at most, relative to a single word match.
RECENCY_WEIGHT = 0.5
#: How much the owner's importance weight contributes at most.
IMPORTANCE_WEIGHT = 1.0


@dataclass(frozen=True, slots=True)
class ScoredMemory:
    """A memory and why it was retrieved."""

    record: MemoryRecord
    score: float
    matched_terms: tuple[str, ...]

    def reason(self) -> str:
        """A one-line explanation of the match."""
        terms = ", ".join(self.matched_terms)
        return f"matched {terms}" if terms else "matched the category"


def score_memory(record: MemoryRecord, query_tokens: list[str]) -> ScoredMemory | None:
    """Score one memory against the query. `None` means no match at all."""
    if not query_tokens:
        return None

    content_tokens = tokenize(record.content)
    matched: list[str] = []

    for query_token in query_tokens:
        if any(tokens_match(query_token, token) for token in content_tokens):
            matched.append(query_token)
            continue
        if tokens_match(query_token, record.category.lower()):
            matched.append(f"category:{query_token}")
            continue
        if any(
            tokens_match(query_token, tag.lower()) for tag in record.tags
        ):
            matched.append(f"tag:{query_token}")

    if not matched:
        return None

    score = float(len(matched))
    for term in matched:
        if term.startswith(("category:", "tag:")):
            score += CATEGORY_WEIGHT - 1.0
    score += _recency_bonus(record)
    score += _importance_bonus(record)
    return ScoredMemory(record=record, score=score, matched_terms=tuple(matched))


def _recency_bonus(record: MemoryRecord) -> float:
    """A small bonus for recently updated memories."""
    from ..core.models import utcnow

    age_days = max(0.0, (utcnow() - record.updated_at).total_seconds() / 86400.0)
    return RECENCY_WEIGHT * (1.0 / (1.0 + age_days / 30.0))


def _importance_bonus(record: MemoryRecord) -> float:
    """The owner's own weight, when they set one."""
    if record.importance is None:
        return 0.0
    return IMPORTANCE_WEIGHT * record.importance


def rank(
    records: list[MemoryRecord], query: str, limit: int | None = None
) -> list[ScoredMemory]:
    """The memories that match `query`, best first.

    `limit` caps how many are returned. A cap of zero means "no limit".
    """
    query_tokens = tokenize(query)
    if not query_tokens:
        return []

    scored = [
        result
        for result in (score_memory(record, query_tokens) for record in records)
        if result is not None
    ]
    scored.sort(
        key=lambda item: (
            item.score,
            item.record.updated_at.timestamp(),
        ),
        reverse=True,
    )
    if limit is not None and limit > 0:
        scored = scored[:limit]
    return scored


__all__ = [
    "CATEGORY_WEIGHT",
    "IMPORTANCE_WEIGHT",
    "RECENCY_WEIGHT",
    "TAG_WEIGHT",
    "ScoredMemory",
    "rank",
    "score_memory",
]
