"""The memory write policy: when is something remembered?

This milestone remembers **only what the owner explicitly asks to be
remembered**. Automatic extraction is designed for — `MemoryPolicy` is the
seam where it would go — but it is not enabled, so personal information is
never persisted without an instruction.

**Recognising an explicit request.** The trigger is a phrase with a memory verb
("remember", "note", "keep in mind") or a forgetting phrase ("forget",
"unremember"). A request that also names a *category* ("remember this as a
project") sets that category.

The verb must be there, and it must be doing something. "Do you remember what
I said about React?" is a question about the conversation, not an instruction
to store anything, so a question is not a write request. "I remember the
password is..." is not an instruction either. The tests cover both.

**What is extracted.** The content is the request with the trigger phrase
removed, so the stored memory is the fact rather than the instruction: "I
prefer short and simple explanations", not "remember that I prefer short and
simple explanations".
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .records import MemoryCategory

#: Verbs that ask CASPER to store something.
REMEMBER_VERBS = (
    "remember",
    "memorise",
    "memorize",
    "note down",
    "note that",
    "keep in mind",
    "make a note of",
    "store",
    "save",
)

#: Verbs that ask CASPER to drop something.
FORGET_VERBS = (
    "forget",
    "unremember",
    "stop remembering",
)

#: Categories the owner can name in a request, and the word that names them.
CATEGORY_WORDS: dict[str, str] = {
    "preference": MemoryCategory.PREFERENCE.value,
    "preferences": MemoryCategory.PREFERENCE.value,
    "personal": MemoryCategory.PERSONAL.value,
    "project": MemoryCategory.PROJECT.value,
    "projects": MemoryCategory.PROJECT.value,
    "technical": MemoryCategory.TECHNICAL.value,
    "decision": MemoryCategory.DECISION.value,
    "decisions": MemoryCategory.DECISION.value,
    "work": MemoryCategory.WORK.value,
    "fact": MemoryCategory.GENERAL.value,
}

_VERB_PATTERN = "|".join(re.escape(verb) for verb in REMEMBER_VERBS)
_FORGET_PATTERN = "|".join(re.escape(verb) for verb in FORGET_VERBS)
_CATEGORY_PATTERN = "|".join(re.escape(word) for word in CATEGORY_WORDS)

#: A polite or conversational opener that may precede the instruction.
_PREFIX = r"(?:please\s+|can you\s+|could you\s+|would you\s+|hey\s+|ok(?:ay)?\s+)"

#: "remember that I prefer X" / "remember: X" / "remember I prefer X"
#:
#: The verb has to lead the message, so "I remember the password is ..." is a
#: statement about the past, not an instruction to store anything.
_REMEMBER_RE = re.compile(
    rf"^\s*(?:{_PREFIX})*(?:{_VERB_PATTERN})\b\s*(?:that\s+|this\s*[:\-]\s*|:)?\s*",
    re.IGNORECASE,
)
_FORGET_RE = re.compile(
    rf"^\s*(?:{_PREFIX})*(?:{_FORGET_PATTERN})\b\s*(?:that\s+|this\s*[:\-]\s*|:)?\s*",
    re.IGNORECASE,
)
#: "as a project", "under preferences", "category: work"
_CATEGORY_RE = re.compile(
    rf"\b(?:as\s+(?:an?\s+)?|under\s+|category\s*[:\-]\s*)({_CATEGORY_PATTERN})\b",
    re.IGNORECASE,
)
#: A sentence ending in a question mark is a question, not an instruction.
_QUESTION = re.compile(r"\?\s*$")

#: Patterns matching sensitive credentials, tokens, or passwords.
_CREDENTIAL_KEY_RE = re.compile(
    r"\b(?:api[_\s]?key|password|passwd|secret|auth[_\s]?token|access[_\s]?token|private[_\s]?key|bearer)\b",
    re.IGNORECASE,
)
_SECRET_FORMAT_RE = re.compile(
    r"\b(?:sk-[a-zA-Z0-9_-]{16,}|ghp_[a-zA-Z0-9]{30,}|xox[baprs]-[a-zA-Z0-9]{10,}|eyJ[a-zA-Z0-9_-]{10,}\.eyJ[a-zA-Z0-9_-]{10,})\b"
)


def contains_credentials(text: str) -> bool:
    """Whether the text appears to contain API keys, passwords, or credentials.

    Memory storage MUST NOT store secret credentials.
    """
    if _SECRET_FORMAT_RE.search(text):
        return True
    if _CREDENTIAL_KEY_RE.search(text) and re.search(r"[:=]|is\s+\S+", text, re.IGNORECASE):
        return True
    return False


@dataclass(frozen=True, slots=True)
class MemoryRequest:
    """An explicit request to remember something."""

    content: str
    category: str = MemoryCategory.GENERAL.value
    action: str = "remember"  # "remember" or "forget"

    @property
    def is_forget(self) -> bool:
        """Whether the owner asked for a memory to be dropped."""
        return self.action == "forget"


def detect_request(text: str) -> MemoryRequest | None:
    """Whether the text asks CASPER to remember or forget something.

    Returns `None` when it does not. A question is not a request, and a
    sentence that merely mentions remembering is not either.
    """
    # A byte-order mark is not whitespace, and a piped line can carry one.
    # Left in place it would defeat the anchored patterns below.
    stripped = text.lstrip("﻿").strip()
    if not stripped:
        return None

    # A question about the memory ("do you remember X?") is not an instruction
    # to write anything.
    if _QUESTION.search(stripped):
        return None

    forget = _FORGET_RE.search(stripped)
    remember = _REMEMBER_RE.search(stripped)
    if forget is None and remember is None:
        return None

    if forget is not None and (remember is None or forget.start() < remember.start()):
        content = _FORGET_RE.sub("", stripped, count=1).strip(" .,:;!?")
        if not content:
            return None
        return MemoryRequest(content=content, action="forget")

    assert remember is not None
    content = _REMEMBER_RE.sub("", stripped, count=1).strip(" .,:;!?")
    if not content:
        return None

    category = MemoryCategory.GENERAL.value
    category_match = _CATEGORY_RE.search(stripped)
    if category_match:
        category = CATEGORY_WORDS[category_match.group(1).lower()]
        content = _CATEGORY_RE.sub("", content).strip(" .,:;!?")
        if not content:
            return None

    return MemoryRequest(content=content, category=category)


def is_explicit_request(text: str) -> bool:
    """Whether the text is an explicit request to remember something."""
    request = detect_request(text)
    return request is not None and not request.is_forget


__all__ = [
    "CATEGORY_WORDS",
    "FORGET_VERBS",
    "REMEMBER_VERBS",
    "MemoryRequest",
    "contains_credentials",
    "detect_request",
    "is_explicit_request",
]
