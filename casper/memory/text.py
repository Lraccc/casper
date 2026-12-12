"""Text helpers shared by the memory subsystem.

Small, dependency-free, and deliberately simple: the memory store is a
personal notebook, and its retrieval has to be explainable to the owner in one
sentence. A light stemmer — prefix matching — is enough to match
"preferences" against "prefer" without pulling in a text-analysis library.
"""

from __future__ import annotations

import re

#: Words that carry no retrieval signal.
STOPWORDS = frozenset(
    {
        "a",
        "about",
        "an",
        "and",
        "any",
        "anything",
        "are",
        "as",
        "ask",
        "asked",
        "at",
        "be",
        "been",
        "being",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "doing",
        "everything",
        "for",
        "from",
        "had",
        "has",
        "have",
        "he",
        "her",
        "here",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "know",
        "known",
        "knows",
        "like",
        "may",
        "me",
        "memory",
        "memories",
        "might",
        "mine",
        "must",
        "my",
        "no",
        "not",
        "nothing",
        "of",
        "on",
        "or",
        "our",
        "please",
        "recall",
        "recalled",
        "remember",
        "remembered",
        "said",
        "say",
        "she",
        "should",
        "so",
        "some",
        "something",
        "tell",
        "told",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "thing",
        "things",
        "this",
        "those",
        "to",
        "too",
        "us",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "whose",
        "why",
        "will",
        "with",
        "would",
        "yes",
        "you",
        "your",
        "yours",
    }
)

_WORD = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """Lowercase word tokens, with stopwords and single characters removed."""
    return [
        word
        for word in _WORD.findall(text.lower())
        if len(word) > 1 and word not in STOPWORDS
    ]


def tokens_match(left: str, right: str) -> bool:
    """Whether two tokens are the same word, allowing a simple suffix.

    "preferences" matches "prefer" and "shortly" matches "short". Two tokens
    shorter than four characters have to be equal — prefix matching on very
    short words matches too much to be useful.
    """
    if left == right:
        return True
    if len(left) < 4 or len(right) < 4:
        return False
    return left.startswith(right) or right.startswith(left)


def normalize(text: str) -> str:
    """A comparable form of a text: lowercased, single-spaced, unpadded."""
    return " ".join(text.lower().split()).strip(" .,:;!?\"'-—")


__all__ = ["STOPWORDS", "normalize", "tokenize", "tokens_match"]
