"""Core domain types.

The vocabulary every CASPER subsystem shares. These are plain data: construction,
identity and minimal validation, nothing more.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable


def utcnow() -> datetime:
    """Current time, timezone-aware UTC."""
    return datetime.now(timezone.utc)


def new_id() -> str:
    """A fresh opaque identifier."""
    return uuid.uuid4().hex


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class Source(StrEnum):
    """Where a request came from."""

    TEXT = "text"
    VOICE = "voice"
    AGENT = "agent"


class MemoryKind(StrEnum):
    """The long-term memory types from ARCHITECTURE.md §3.9."""

    PREFERENCE = "preference"
    PROJECT = "project"
    FACT = "fact"
    EPISODE = "episode"


class PermissionTier(StrEnum):
    """The four permission tiers from ARCHITECTURE.md §3.17."""

    SAFE = "safe"
    ROUTINE = "routine"
    SENSITIVE = "sensitive"
    CRITICAL = "critical"


class Decision(StrEnum):
    """How a permission request was resolved."""

    AUTO = "auto"
    APPROVED = "approved"
    DENIED = "denied"
    TIMED_OUT = "timed_out"


@dataclass(frozen=True, slots=True)
class Message:
    """One message in a conversation."""

    role: Role
    content: str
    timestamp: datetime = field(default_factory=utcnow)


@dataclass(frozen=True, slots=True)
class Request:
    """A normalised request for CASPER to answer."""

    text: str
    request_id: str = field(default_factory=new_id)
    source: Source = Source.TEXT
    timestamp: datetime = field(default_factory=utcnow)
    conversation_id: str | None = None

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("Request.text must not be empty")


@dataclass(frozen=True, slots=True)
class Response:
    """CASPER's answer to a request."""

    text: str
    request_id: str
    timestamp: datetime = field(default_factory=utcnow)
    model: str | None = None
    fallback_used: bool = False


@dataclass(frozen=True, slots=True)
class Turn:
    """A request paired with its response."""

    request: Request
    response: Response


@dataclass(slots=True)
class Conversation:
    """An ordered sequence of turns."""

    conversation_id: str = field(default_factory=new_id)
    turns: list[Turn] = field(default_factory=list)
    started_at: datetime = field(default_factory=utcnow)

    def add(self, turn: Turn) -> None:
        self.turns.append(turn)


@dataclass(frozen=True, slots=True)
class ToolCall:
    """A tool invocation proposed by a model."""

    call_id: str
    name: str
    arguments: dict[str, Any]
    agent: str


@dataclass(frozen=True, slots=True)
class ToolResult:
    """The outcome of a tool invocation, returned to the model as a tool result."""

    call_id: str
    success: bool
    output: str = ""
    error: str | None = None


@dataclass(frozen=True, slots=True)
class MemoryItem:
    """A durable thing CASPER knows."""

    content: str
    kind: MemoryKind
    scope: str = "user"
    item_id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class PermissionDecision:
    """The record of one permission decision."""

    tool: str
    tier: PermissionTier
    decision: Decision
    reason: str = ""
    timestamp: datetime = field(default_factory=utcnow)

    @property
    def allowed(self) -> bool:
        return self.decision in (Decision.AUTO, Decision.APPROVED)


@runtime_checkable
class RequestHandler(Protocol):
    """Handles a request and produces a response.

    Phase 1 ships an echo handler; Phase 2 replaces it with the Central
    Intelligence. The seam exists so the core never imports an AI engine.
    """

    async def handle(self, request: Request) -> Response: ...


__all__ = [
    "Conversation",
    "Decision",
    "MemoryItem",
    "MemoryKind",
    "Message",
    "PermissionDecision",
    "PermissionTier",
    "Request",
    "RequestHandler",
    "Response",
    "Role",
    "Source",
    "ToolCall",
    "ToolResult",
    "Turn",
    "new_id",
    "utcnow",
]
