"""The core event bus: how core lifecycle events reach a surface.

A surface — the HUD today, the voice presence indicator tomorrow — needs to
know what the core is doing as it happens: a request started, a tool was
called, a permission prompt is waiting for the owner. The bus is how it
learns, without the core knowing that any surface exists.

**The bus is a projection, not a second source of truth.** It carries facts
the core already holds, keyed by the `request_id` that already ties one
request end to end (ARCHITECTURE.md §9). A subscriber that missed an event
can ask the core for the current state; the bus never holds state that
outlives the request that produced it.

**The vocabulary is nine names, and only nine.** They were derived
independently by the voice and HUD teams, and both arrived at the same set —
which is the best evidence available that the names are natural rather than
invented. They are deliberately *not* the provider event vocabulary
(`EventKind`: `TEXT`/`TOOL_CALL`/`USAGE`, D24): that vocabulary describes
what came back from a model provider, while these describe what the core
is doing. Reusing the provider names would imply an equivalence that does
not exist.

| Event | Means |
|---|---|
| `request.started` | A request entered the intelligence layer |
| `text.delta` | A fragment of a streamed answer |
| `request.finished` | The request ended, with routing metadata |
| `tool.call` | A tool call was proposed |
| `tool.refused` | A tool call was refused (allowlist or gate) |
| `permission.pending` | The gate is waiting for the owner |
| `permission.decision` | The gate decided — names the question it answered |
| `subsystem.health` | A subsystem changed state |
| `voice.state` | The voice subsystem changed state |
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator

logger = logging.getLogger("casper.core.events")


@dataclass(frozen=True, slots=True)
class Event:
    """One thing the core did.

    `request_id` is the correlation ID: the same one the logs carry, so a
    frame in a surface and a line in the log can be tied together. It is
    empty for events that belong to no request — a subsystem health change,
    for instance.
    """

    type: str
    data: dict[str, Any] = field(default_factory=dict)
    request_id: str = ""
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        """The event as plain data, ready to be sent as JSON."""
        return {
            "type": self.type,
            "request_id": self.request_id or None,
            "ts": self.timestamp.isoformat(),
            "data": self.data,
        }


class EventBus:
    """Delivers events to whoever is listening.

    Each subscriber gets its own queue, so one slow or dead surface cannot
    block the core — a dropped event is always better than a stalled tool
    call. A queue that overflows drops its oldest event and says so: the
    surface recovers from the snapshot endpoint, and a surface that has lost
    its place must not be fed a stale event as if it were current.
    """

    #: How many events a subscriber may fall behind before the oldest is
    #: dropped. A surface that is this far behind is not watching anyway.
    QUEUE_SIZE = 256

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[Event]] = set()

    @property
    def subscriber_count(self) -> int:
        """How many surfaces are listening."""
        return len(self._subscribers)

    def publish(self, event: Event) -> None:
        """Tell every subscriber about something that happened.

        Publishing never blocks and never raises: a broken subscriber must
        not be able to break the core.
        """
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # The subscriber is too far behind. Drop its oldest event
                # and keep going — the surface can resynchronise from the
                # snapshot, and it must not stall the core.
                try:
                    queue.get_nowait()
                    queue.put_nowait(event)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    logger.warning(
                        "an event subscriber could not keep up",
                        extra={"context": {"event": event.type}},
                    )

    def emit(
        self,
        type: str,
        data: dict[str, Any] | None = None,
        *,
        request_id: str = "",
    ) -> None:
        """Publish an event. The common case."""
        self.publish(Event(type=type, data=data or {}, request_id=request_id))

    def subscribe(self) -> asyncio.Queue[Event]:
        """A new subscriber's queue. Unsubscribe when the surface goes away."""
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=self.QUEUE_SIZE)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[Event]) -> None:
        """Drop a subscriber."""
        self._subscribers.discard(queue)

    async def stream(self, queue: asyncio.Queue[Event]) -> AsyncIterator[Event]:
        """The events for one subscriber, until it unsubscribes."""
        while True:
            yield await queue.get()

    def close(self) -> None:
        """Drop every subscriber. Used at shutdown."""
        for queue in list(self._subscribers):
            self._subscribers.discard(queue)


__all__ = ["Event", "EventBus"]
