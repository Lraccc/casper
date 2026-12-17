"""Application lifecycle and the subsystem registry.

The core owns the process: it constructs dependencies, starts registered
subsystems in order, reports health, and shuts everything down cleanly.

It deliberately knows nothing about any particular feature. A subsystem
registers itself and the core never imports one.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from .errors import LifecycleError

logger = logging.getLogger("casper.core.lifecycle")


class Health(StrEnum):
    """The state of a subsystem."""

    STARTING = "starting"
    UP = "up"
    DEGRADED = "degraded"
    DOWN = "down"
    STOPPED = "stopped"


@runtime_checkable
class Subsystem(Protocol):
    """A registered part of CASPER.

    Implement `start` and `stop`; the rest are optional.
    """

    name: str

    async def start(self) -> None: ...

    async def stop(self) -> None: ...


@dataclass(slots=True)
class Registration:
    """A subsystem and the order it starts in."""

    subsystem: Subsystem
    priority: int = 100
    health: Health = Health.STARTING

    @property
    def name(self) -> str:
        return getattr(self.subsystem, "name", type(self.subsystem).__name__)


@dataclass(slots=True)
class Core:
    """The CASPER core application.

    Build it, register subsystems, then `start()` it.

    `bus` is the event bus the core publishes health changes on. It is
    optional: without one the core works exactly as before, and a surface
    sees no health events.
    """

    name: str = "CASPER"
    registrations: list[Registration] = field(default_factory=list)
    _started: bool = False
    _stopping: bool = False
    bus: Any = None

    def register(self, subsystem: Subsystem, priority: int = 100) -> None:
        """Register a subsystem.

        Lower priority starts first. Subsystems with equal priority start in
        registration order.
        """
        if self._started:
            raise LifecycleError(
                "cannot register a subsystem after startup",
                hint="register everything before calling start()",
            )
        self.registrations.append(Registration(subsystem=subsystem, priority=priority))

    def _publish_health(self, name: str, health: Health) -> None:
        """Tell the surfaces that a subsystem's health changed.

        The core owns this event (D32): it is the only place a subsystem's
        health actually changes, so it is the only place the event can be
        published honestly.
        """
        if self.bus is None:
            return
        self.bus.emit("subsystem.health", {"name": name, "health": health.value})

    def health_report(self) -> dict[str, str]:
        """The current health of the core and every registered subsystem."""
        report = {"core": "up" if self._started and not self._stopping else "down"}
        report.update({reg.name: reg.health.value for reg in self.registrations})
        return report

    async def start(self) -> None:
        """Start every registered subsystem in priority order."""
        if self._started:
            raise LifecycleError("core is already started")
        self._started = True
        self._stopping = False

        ordered = sorted(
            enumerate(self.registrations), key=lambda pair: (pair[1].priority, pair[0])
        )
        for _, reg in ordered:
            try:
                await reg.subsystem.start()
            except Exception as exc:
                reg.health = Health.DOWN
                self._publish_health(reg.name, Health.DOWN)
                logger.error(
                    "subsystem failed to start",
                    extra={"context": {"subsystem": reg.name, "error": str(exc)}},
                )
                await self._shutdown_started(ordered)
                raise LifecycleError(
                    f"subsystem {reg.name!r} failed to start: {exc}",
                    hint="check the logs for the full traceback",
                ) from exc
            reg.health = Health.UP
            self._publish_health(reg.name, Health.UP)
            logger.info(
                "subsystem started", extra={"context": {"subsystem": reg.name}}
            )

    async def stop(self) -> None:
        """Stop every started subsystem, in reverse order."""
        if not self._started or self._stopping:
            return
        self._stopping = True
        await self._shutdown_started(
            list(enumerate(self.registrations)),
            reverse=True,
        )
        self._started = False
        self._stopping = False

    async def _shutdown_started(
        self, ordered: list[tuple[int, Registration]], reverse: bool = False
    ) -> None:
        """Stop subsystems that were started, tolerating individual failures."""
        entries = list(reversed(ordered)) if reverse else ordered
        for _, reg in entries:
            if reg.health is not Health.UP:
                continue
            try:
                await reg.subsystem.stop()
                reg.health = Health.STOPPED
                self._publish_health(reg.name, Health.STOPPED)
                logger.info(
                    "subsystem stopped", extra={"context": {"subsystem": reg.name}}
                )
            except Exception as exc:
                reg.health = Health.DOWN
                self._publish_health(reg.name, Health.DOWN)
                logger.error(
                    "subsystem failed to stop",
                    extra={"context": {"subsystem": reg.name, "error": str(exc)}},
                )


__all__ = [
    "Core",
    "Health",
    "Registration",
    "Subsystem",
]
