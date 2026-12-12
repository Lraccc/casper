"""The model registry: what models CASPER knows about.

A registry entry says what a model *is* and what it is *known to do*. The
distinction matters, and it is the reason this file exists:

* **VERIFIED** — the capability was confirmed by the provider, or by a test
  against it. Streaming is the one the OpenAI-compatible adapter can verify,
  because the interface guarantees it.
* **CONFIGURED** — the owner said so in the configuration. Trusted as a
  statement of intent, not as a fact about the model.
* **UNKNOWN** — nobody has said anything. An OpenAI-compatible endpoint being
  OpenAI-compatible does **not** mean it supports tools or vision, and the
  registry never claims it does.

**Adding a model** is an entry, not a code change: the router reads the
entries and the configuration, and knows nothing about any particular model.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from enum import StrEnum

from ..core.errors import ConfigError
from ..providers.base import Capability
from .tasks import TaskCategory

logger = logging.getLogger("casper.intelligence.registry")


class Availability(StrEnum):
    """Whether a model can be used right now."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


class CapabilityConfidence(StrEnum):
    """How much is known about a capability."""

    #: Confirmed by the provider or by a test.
    VERIFIED = "verified"
    #: Stated by the owner in the configuration.
    CONFIGURED = "configured"
    #: Nobody has said anything.
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ModelEntry:
    """One model CASPER can route to."""

    id: str
    provider: str
    display_name: str = ""
    #: The task categories this model is configured for.
    categories: tuple[str, ...] = (TaskCategory.GENERAL.value,)
    #: The context window, when it is known. `None` means "not known".
    context_size: int | None = None
    streaming: bool = True
    tools: bool | None = None
    vision: bool | None = None
    availability: Availability = Availability.UNKNOWN
    input_cost_per_mtok: float | None = None
    output_cost_per_mtok: float | None = None
    #: How much is known about each capability.
    confidence: CapabilityConfidence = CapabilityConfidence.UNKNOWN
    #: Optional notes — free-form, for the owner.
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValueError("a model entry needs an id")
        if not self.provider.strip():
            raise ValueError("a model entry needs a provider")
        if self.context_size is not None and self.context_size <= 0:
            raise ValueError("the context window must be greater than zero")
        if self.input_cost_per_mtok is not None and self.input_cost_per_mtok < 0:
            raise ValueError("the input cost cannot be negative")
        if self.output_cost_per_mtok is not None and self.output_cost_per_mtok < 0:
            raise ValueError("the output cost cannot be negative")

    @property
    def name(self) -> str:
        """The display name, falling back to the id."""
        return self.display_name or self.id

    def supports(self, capability: Capability) -> bool:
        """Whether the model supports a capability, as far as we know.

        A capability nobody has confirmed is reported as *not* supported:
        the router must never select a model on the strength of a capability
        it cannot vouch for.
        """
        if capability is Capability.STREAMING:
            return self.streaming
        if capability is Capability.TOOLS:
            return bool(self.tools)
        if capability is Capability.VISION:
            return bool(self.vision)
        return False

    def serves(self, category: str) -> bool:
        """Whether the model is configured for a task category."""
        return category in self.categories

    def is_available(self) -> bool:
        """Whether the model can be used.

        An unknown availability is treated as available: it is the normal
        state for a model nobody has probed, and refusing to use it would
        mean no model could ever be used without a live check first.
        """
        return self.availability is not Availability.UNAVAILABLE

    def with_changes(self, **changes: object) -> ModelEntry:
        """A copy with the given fields replaced."""
        return replace(self, **changes)  # type: ignore[arg-type]

    def summary(self) -> str:
        """A one-line description for the CLI."""
        parts = [self.id, f"provider={self.provider}"]
        parts.append(f"categories={','.join(self.categories)}")
        if self.context_size:
            parts.append(f"context={self.context_size}")
        parts.append(f"streaming={'yes' if self.streaming else 'no'}")
        for label, value in (("tools", self.tools), ("vision", self.vision)):
            if value is None:
                parts.append(f"{label}=unknown")
            else:
                parts.append(f"{label}={'yes' if value else 'no'}")
        parts.append(f"availability={self.availability.value}")
        return "  ".join(parts)


@dataclass(slots=True)
class ModelRegistry:
    """The models CASPER knows about.

    The registry is the only place a model id appears; the router asks it
    what exists, and the configuration says which of them to use.
    """

    entries: dict[str, ModelEntry] = field(default_factory=dict)
    #: The provider these models belong to. An entry may name its own.
    provider: str = "omniroute"

    def add(self, entry: ModelEntry) -> ModelEntry:
        """Add or replace a model entry, and return it."""
        if entry.id in self.entries:
            logger.info(
                "model entry replaced",
                extra={"context": {"model": entry.id}},
            )
        self.entries[entry.id] = entry
        return entry

    def get(self, model_id: str) -> ModelEntry | None:
        """One model by id, or `None`."""
        return self.entries.get(model_id)

    def require(self, model_id: str) -> ModelEntry:
        """One model by id, or a clear failure."""
        entry = self.entries.get(model_id)
        if entry is None:
            raise ConfigError(
                f"no model named {model_id!r} is known",
                hint="run /models to see what is configured",
            )
        return entry

    def all(self) -> list[ModelEntry]:
        """Every model, in registration order."""
        return list(self.entries.values())

    def for_category(self, category: str) -> list[ModelEntry]:
        """The models configured for a task category."""
        return [entry for entry in self.entries.values() if entry.serves(category)]

    def remove(self, model_id: str) -> bool:
        """Remove a model. Returns whether it was there."""
        return self.entries.pop(model_id, None) is not None

    def update(self, model_id: str, **changes: object) -> ModelEntry:
        """Change a model's metadata, and return the updated entry."""
        entry = self.require(model_id)
        updated = entry.with_changes(**changes)
        self.entries[model_id] = updated
        logger.info(
            "model metadata updated",
            extra={"context": {"model": model_id, "fields": sorted(changes)}},
        )
        return updated

    def __len__(self) -> int:
        return len(self.entries)


__all__ = [
    "Availability",
    "CapabilityConfidence",
    "ModelEntry",
    "ModelRegistry",
]
