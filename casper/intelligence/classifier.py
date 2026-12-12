"""Task classification: what kind of work is this request?

The classifier is **deterministic keyword scoring**, not a model call. Two
reasons, both from the architecture:

* **Latency.** The v1 provider is free and slow — 20–40s per call (D10). A
  classification call before every request would double the wait for a
  decision the router can make in microseconds.
* **Explainability.** The owner asks "why did you select this model?", and the
  answer has to be a sentence, not a transcript of a hidden prompt.

**How a request is classified.** Each category declares keywords and phrases.
The request's tokens are matched against them; the category with the highest
score wins, and its matched terms are reported so the decision can be
explained. A request that matches nothing is `general` — the everyday
default, and the one that needs no explanation.

**Confidence.** `high` means a category's own phrases matched outright.
`low` means only single keywords did, which is a weaker signal. Both are
reported; neither is hidden.

**Extensibility.** A category's keywords live in one table. A new category is
a new entry — no change to the classifier, the router or the registry.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..memory.text import tokenize, tokens_match
from .tasks import TaskCategory

#: The keyword table. A category's phrases match on the whole phrase; its
#: keywords match on a single token.
CATEGORY_KEYWORDS: dict[str, dict[str, tuple[str, ...]]] = {
    TaskCategory.CODING.value: {
        "phrases": (
            "code review",
            "write a function",
            "write a script",
            "debug this",
            "fix the bug",
            "refactor this",
            "unit test",
            "compile error",
            "stack trace",
            "type error",
            "syntax error",
        ),
        "keywords": (
            "code",
            "codes",
            "coding",
            "function",
            "functions",
            "method",
            "class",
            "bug",
            "bugs",
            "debug",
            "debugging",
            "python",
            "javascript",
            "typescript",
            "rust",
            "golang",
            "java",
            "csharp",
            "sql",
            "bash",
            "regex",
            "api",
            "compile",
            "compiler",
            "exception",
            "stack",
            "traceback",
            "refactor",
            "variable",
            "syntax",
            "react",
            "html",
            "css",
        ),
    },
    TaskCategory.REASONING.value: {
        "phrases": (
            "trade-off",
            "trade off",
            "tradeoffs",
            "architect the",
            "architecture of",
            "step by step",
            "why does",
            "how does",
            "compare the",
            "pros and cons",
            "root cause",
        ),
        "keywords": (
            "why",
            "reasoning",
            "reason",
            "analyse",
            "analyze",
            "analysis",
            "architect",
            "architecture",
            "design",
            "tradeoff",
            "tradeoffs",
            "consider",
            "implication",
            "implications",
            "consequence",
            "consequences",
            "strategy",
            "proof",
            "derive",
            "prove",
            "evaluate",
            "compare",
            "logical",
            "logic",
            "plan",
        ),
    },
    TaskCategory.WRITING.value: {
        "phrases": (
            "write an email",
            "write a letter",
            "write a story",
            "write a blog",
            "draft an email",
            "draft a",
            "rewrite this",
            "proofread",
            "summarize this",
            "summarise this",
            "edit this text",
            "shorten this",
            "make this shorter",
        ),
        "keywords": (
            "write",
            "writes",
            "writing",
            "draft",
            "drafts",
            "rewrite",
            "proofread",
            "edit",
            "editing",
            "rephrase",
            "tone",
            "prose",
            "story",
            "poem",
            "email",
            "letter",
            "blog",
            "post",
            "article",
            "copywriting",
            "narrative",
        ),
    },
    TaskCategory.RESEARCH.value: {
        "phrases": (
            "look up",
            "find out about",
            "compare the sources",
            "summarize the research",
            "gather information",
        ),
        "keywords": (
            "research",
            "sources",
            "source",
            "investigate",
            "investigation",
            "study",
            "studies",
            "literature",
            "compare",
            "comparison",
            "survey",
            "find",
            "lookup",
            "gather",
            "facts",
            "evidence",
            "according",
            "cite",
            "citation",
        ),
    },
    TaskCategory.GENERAL.value: {
        "phrases": (),
        "keywords": (),
    },
}

#: The fallback when nothing matches.
DEFAULT_CATEGORY = TaskCategory.GENERAL.value


@dataclass(frozen=True, slots=True)
class Classification:
    """The classified task and why."""

    category: str
    confidence: str  # "high" or "low"
    matched_terms: tuple[str, ...] = ()
    alternatives: tuple[tuple[str, float], ...] = field(default=())

    def reason(self) -> str:
        """A one-line explanation of the classification."""
        if not self.matched_terms:
            return f"classified as {self.category} — no task-specific signal"
        terms = ", ".join(self.matched_terms)
        return f"classified as {self.category} (matched {terms})"


def _phrase_hits(text: str, phrases: tuple[str, ...]) -> list[str]:
    """Which of the category's phrases appear in the text."""
    lowered = text.lower()
    return [phrase for phrase in phrases if phrase in lowered]


def _keyword_hits(tokens: list[str], keywords: tuple[str, ...]) -> list[str]:
    """Which of the category's keywords appear in the text's tokens."""
    hits: list[str] = []
    for token in tokens:
        for keyword in keywords:
            if tokens_match(token, keyword) and keyword not in hits:
                hits.append(keyword)
                break
    return hits


def classify(text: str) -> Classification:
    """Classify a request into a task category.

    The highest-scoring category wins; a tie goes to the earlier category in
    the table, so the result is stable. Nothing matched means `general`.
    """
    # A byte-order mark is not whitespace and would defeat the tokenization.
    text = text.lstrip("﻿")
    tokens = tokenize(text)
    if not tokens:
        return Classification(category=DEFAULT_CATEGORY, confidence="low")

    scores: list[tuple[float, str, list[str], bool]] = []
    for category, keywords in CATEGORY_KEYWORDS.items():
        if category == DEFAULT_CATEGORY:
            continue
        phrases = _phrase_hits(text, keywords["phrases"])
        hits = _keyword_hits(tokens, keywords["keywords"])
        if not phrases and not hits:
            continue
        # A whole phrase is a much stronger signal than a single keyword.
        score = len(phrases) * 3.0 + len(hits)
        scores.append((score, category, phrases + hits, bool(phrases)))

    if not scores:
        return Classification(category=DEFAULT_CATEGORY, confidence="low")

    scores.sort(key=lambda entry: entry[0], reverse=True)
    score, category, matched, has_phrase = scores[0]
    alternatives = tuple(
        (name, value) for value, name, _, _ in scores[1:] if value > 0
    )
    return Classification(
        category=category,
        confidence="high" if has_phrase else "low",
        matched_terms=tuple(matched),
        alternatives=alternatives,
    )


__all__ = [
    "CATEGORY_KEYWORDS",
    "DEFAULT_CATEGORY",
    "Classification",
    "classify",
]
