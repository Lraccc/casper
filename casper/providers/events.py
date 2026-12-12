"""The provider event vocabulary.

Everything above the provider boundary speaks in terms of these events
(ARCHITECTURE.md §3.2, D24). A tool call is not text — it is a structured
request with a name and arguments — so carrying tool calls inside prose and
parsing them back would be exactly the provider-specific string matching the
provider boundary exists to prevent.

Three kinds, and only three:

* `TEXT` — a fragment of the answer.
* `TOOL_CALL` — the model is asking for a tool to be run.
* `USAGE` — the provider's own accounting for the request.

The change is additive: the provider still streams text deltas through
`complete()`, and every existing caller keeps working unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class EventKind(StrEnum):
    """What kind of thing the provider produced."""

    TEXT = "text"
    TOOL_CALL = "tool_call"
    USAGE = "usage"


@dataclass(frozen=True, slots=True)
class ToolCallRequest:
    """A tool invocation the model asked for.

    * `call_id` — the provider's id for this call. The tool result must carry
      it back, so the provider can pair the two.
    * `name` — the tool's name, exactly as the model wrote it.
    * `arguments` — the parsed arguments. Empty when the model sent something
      that is not valid JSON; `parse_error` then says what went wrong.
    * `raw_arguments` — the arguments as the model sent them, before parsing.
      Kept so a parse failure can be reported to the model verbatim.
    """

    call_id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    raw_arguments: str = ""
    parse_error: str | None = None


@dataclass(frozen=True, slots=True)
class Usage:
    """The provider's own token accounting for one request.

    These are the provider's exact counts, not estimates. Cost is still not
    reported: the compatible interface carries no price per model (D24).
    """

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True, slots=True)
class ToolSchema:
    """A tool, as the model sees it.

    The JSON schema is the contract between the tool and the model: it is
    what the model is shown and what its arguments are checked against.
    """

    name: str
    description: str = ""
    parameters: dict[str, Any] = field(default_factory=dict)

    def to_wire(self) -> dict[str, Any]:
        """The schema in the OpenAI-compatible wire format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass(frozen=True, slots=True)
class ProviderEvent:
    """One thing the provider produced.

    `model` carries the id the provider says answered, when it reports one.
    It is set on the first event of a response and on any later event whose
    model differs, so a caller can take the last non-empty value it sees.
    """

    kind: EventKind
    text: str = ""
    tool_call: ToolCallRequest | None = None
    usage: Usage | None = None
    model: str = ""


__all__ = [
    "EventKind",
    "ProviderEvent",
    "ToolCallRequest",
    "ToolSchema",
    "Usage",
]
