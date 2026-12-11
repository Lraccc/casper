"""The provider contract.

Everything above the provider boundary speaks in terms of messages, models and
streamed text. No provider-specific type crosses this line, so swapping or
adding a provider never requires a change above it (ARCHITECTURE.md §3.2).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import AsyncIterator, Protocol, Sequence, runtime_checkable

from ..core.lifecycle import Health
from ..core.models import Message


class Capability(StrEnum):
    """What a model can do."""

    STREAMING = "streaming"
    TOOLS = "tools"
    VISION = "vision"


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """A model the provider can serve.

    Cost and context size are `None` when the provider does not report them.
    Nothing here is hardcoded per model — the provider reports what it knows.
    """

    id: str
    context_size: int | None = None
    capabilities: frozenset[Capability] = frozenset()
    input_cost_per_mtok: float | None = None
    output_cost_per_mtok: float | None = None


@runtime_checkable
class Provider(Protocol):
    """An AI provider.

    `complete` streams text deltas; it does not assemble them. The layer above
    decides how to present them and whether to record them.
    """

    name: str

    async def capabilities(self) -> frozenset[Capability]: ...

    async def models(self) -> list[ModelInfo]: ...

    def complete(
        self, messages: Sequence[Message], *, model: str | None = None
    ) -> AsyncIterator[str]: ...

    async def health(self) -> Health: ...


__all__ = [
    "Capability",
    "ModelInfo",
    "Provider",
]
