"""Task categories: what kind of work a request is.

A category is a plain string on the model registry's entries, and an enum
here only to spell the built-in set consistently. Adding a category is a
one-word change and never a rewrite of the router: the classifier scores
whatever keywords a category declares, and the router looks up whatever the
configuration assigns.
"""

from __future__ import annotations

from enum import StrEnum


class TaskCategory(StrEnum):
    """The kinds of work CASPER routes.

    These are conveniences, not a closed set — a model entry may name any
    category string, and the router will route to it.
    """

    GENERAL = "general"
    CODING = "coding"
    REASONING = "reasoning"
    WRITING = "writing"
    RESEARCH = "research"


#: The built-in categories, in the order the CLI lists them.
DEFAULT_CATEGORIES: tuple[str, ...] = tuple(category.value for category in TaskCategory)


__all__ = ["DEFAULT_CATEGORIES", "TaskCategory"]
