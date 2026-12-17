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
    """One message in a conversation.

    * `tool_calls` — the tool calls an assistant message asked for. Empty for
      every other role. The provider needs them to pair a result with the
      call that asked for it.
    * `tool_call_id` — the call a tool message answers. Empty for every other
      role.
    * `request_id` — the request the message belongs to. Empty for a message
      that belongs to no request (a restored turn, say). It is the
      correlation id every event carries, and it is what lets a surface
      tell which of the shared history's messages are *its* turn when two
      surfaces turn at the same time.
    """

    role: Role
    content: str
    timestamp: datetime = field(default_factory=utcnow)
    tool_calls: tuple["ToolCall", ...] = ()
    tool_call_id: str = ""
    request_id: str = ""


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
    """The outcome of a tool invocation, returned to the model as a tool result.

    `recoverable` says whether the model may reasonably try something else.
    A denied permission is recoverable — the run continues and the model can
    choose another path (ARCHITECTURE.md §3.17).
    """

    call_id: str
    success: bool
    output: str = ""
    error: str | None = None
    recoverable: bool = True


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
    """The record of one permission decision.

    `arguments` and `agent` are what the audit trail needs: a decision that
    does not say *what* was asked for, or *who* asked, cannot be reviewed
    afterwards.

    `request_id` ties the decision to the request that caused it. The gate
    is called from inside a run, which already holds the correlation ID, so
    recording it here costs one field and gives a surface that shows both a
    request trace and a permission history a way to line them up.

    `prompt_id` names the *question* this decision answers. The request id
    says which turn the decision belongs to; the prompt id says which of
    that turn's questions it settles. A turn can ask about the same tool
    twice, and a surface that matches the decision on the tool alone would
    remove both questions when only one was answered.
    """

    tool: str
    tier: PermissionTier
    decision: Decision
    reason: str = ""
    timestamp: datetime = field(default_factory=utcnow)
    arguments: dict[str, Any] = field(default_factory=dict)
    agent: str = ""
    request_id: str = ""
    prompt_id: str = ""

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
