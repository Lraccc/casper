"""A read-only projection of what was sent to the provider.

ROADMAP Phase 7's Definition of Done asks for this: *"The UI shows what a
provider call sent, so nothing leaves the machine invisibly."* Without it a
surface would have to re-derive the outbound request from the conversation,
which is a second source of truth about what went out.

**Its own redaction policy.** The blanket `redact()` masks every value under
a key named `content` — which is right for the audit log, where a tool's
payload may be a file body, and wrong here, where `content` is exactly the
key a message body arrives under. Applying `redact()` unchanged would show
`***REDACTED***` in place of every message and defeat the requirement.

So the policy here is explicit:

| What | Policy |
|---|---|
| Registered secret *values* (`register_secret`) | Masked by value, always |
| Credential-bearing keys | Masked entirely |
| Message bodies under `content` | Shown — it is the owner's own conversation |

The policy lives in the core on purpose. A frontend that strips or restores
redaction is a second policy engine, and the two would eventually disagree
about what is safe to show.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Sequence

from .logging import MASK, mask_secrets
from .models import Message

logger = logging.getLogger("casper.core.provider_trace")

#: The keys whose value is masked entirely. The same list as the logging
#: boundary's, minus `content` — that one is the whole point of this file.
_CREDENTIAL_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "authorization",
        "auth_token",
        "credential",
        "password",
        "secret",
        "token",
    }
)


def redact_for_display(value: Any) -> Any:
    """Mask secrets and credential-bearing keys, but show message bodies.

    Unlike `redact()`, a key named `content` is treated like any other key:
    its value is walked, and the secret *values* inside it are masked. The
    body itself survives.
    """
    if isinstance(value, str):
        return mask_secrets(value)
    if isinstance(value, dict):
        redacted = {}
        for key, item in value.items():
            if isinstance(key, str) and key.lower() in _CREDENTIAL_KEYS:
                redacted[key] = MASK
            else:
                redacted[key] = redact_for_display(item)
        return redacted
    if isinstance(value, (list, tuple)):
        return type(value)(redact_for_display(item) for item in value)
    return value


@dataclass(frozen=True, slots=True)
class ProviderCall:
    """One outbound provider request, as it was sent."""

    request_id: str
    model: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    tools: list[dict[str, Any]] = field(default_factory=list)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    #: The call's own id. A request may make several calls — a tool-using
    #: turn makes one to ask for the tool and another to carry the result —
    #: so the request id alone does not identify a call.
    call_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        """The call as plain data, ready to be sent as JSON."""
        return {
            "call_id": self.call_id,
            "request_id": self.request_id,
            "model": self.model,
            "messages": self.messages,
            "tools": self.tools,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }


def project_messages(messages: Sequence[Message]) -> list[dict[str, Any]]:
    """The messages of a request, as plain data, under the display policy."""
    projected = []
    for message in messages:
        projected.append(
            {
                "role": str(message.role),
                "content": redact_for_display(message.content),
                "tool_calls": [
                    {
                        "id": call.call_id,
                        "name": call.name,
                        "arguments": redact_for_display(dict(call.arguments)),
                    }
                    for call in message.tool_calls
                ],
                "tool_call_id": message.tool_call_id,
            }
        )
    return projected


class ProviderCallLog:
    """The provider calls of this session, oldest first.

    In memory for the life of the session, like the audit log's entries: the
    audit file already holds the durable record of what ran, and this holds
    what was *sent*.

    **A list, not a map.** A request may make several calls — a tool-using
    turn makes one to ask for the tool and another to carry the result — so
    a map keyed by `request_id` would keep only the last round and hide the
    call that asked for the tool.
    """

    def __init__(self, *, limit: int = 100) -> None:
        """Bind the log to a maximum number of retained calls.

        The limit keeps a long session from growing without bound. The
        oldest call is dropped first.
        """
        self._calls: list[ProviderCall] = []
        self._limit = limit
        self._counter = 0

    def record(
        self,
        request_id: str,
        *,
        model: str,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]] = (),
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        total_tokens: int | None = None,
    ) -> ProviderCall:
        """Record one outbound call, and return the projection."""
        self._counter += 1
        call = ProviderCall(
            call_id=f"call-{self._counter}",
            request_id=request_id,
            model=model,
            messages=project_messages(messages),
            tools=[redact_for_display(dict(tool)) for tool in tools],
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )
        self._calls.append(call)
        while len(self._calls) > self._limit:
            self._calls.pop(0)
        return call

    def get(self, request_id: str) -> ProviderCall | None:
        """The last call for a `request_id`, or `None`.

        A request that made several calls has several entries; this returns
        the one that carried the answer.
        """
        for call in reversed(self._calls):
            if call.request_id == request_id:
                return call
        return None

    def for_request(self, request_id: str) -> list[ProviderCall]:
        """Every call of one request, oldest first."""
        return [call for call in self._calls if call.request_id == request_id]

    def recent(self, limit: int | None = None) -> list[ProviderCall]:
        """The calls, newest last."""
        calls = list(self._calls)
        if limit is not None:
            calls = calls[-limit:]
        return calls

    def clear(self) -> None:
        """Forget every recorded call."""
        self._calls.clear()


__all__ = [
    "ProviderCall",
    "ProviderCallLog",
    "project_messages",
    "redact_for_display",
]
