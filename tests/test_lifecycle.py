"""Application lifecycle and the subsystem registry.

A subsystem must be addable by implementing one interface and registering it,
with no edit to the core startup logic.
"""

from __future__ import annotations

import pytest

from casper.core.errors import LifecycleError
from casper.core.lifecycle import Core, Health


class RecordingSubsystem:
    """A subsystem that records when it was started and stopped."""

    def __init__(self, name: str, events: list[str]) -> None:
        self.name = name
        self._events = events

    async def start(self) -> None:
        self._events.append(f"start:{self.name}")

    async def stop(self) -> None:
        self._events.append(f"stop:{self.name}")


class FailingSubsystem:
    name = "failing"

    async def start(self) -> None:
        raise RuntimeError("boom")

    async def stop(self) -> None:
        pass


class TestCore:
    async def test_starts_and_stops_subsystems(self):
        events: list[str] = []
        core = Core()
        core.register(RecordingSubsystem("alpha", events))
        await core.start()
        await core.stop()
        assert events == ["start:alpha", "stop:alpha"]

    async def test_health_is_up_after_start(self):
        events: list[str] = []
        core = Core()
        core.register(RecordingSubsystem("alpha", events))
        await core.start()
        assert core.health_report() == {"core": "up", "alpha": "up"}
        await core.stop()

    async def test_health_is_stopped_after_shutdown(self):
        events: list[str] = []
        core = Core()
        core.register(RecordingSubsystem("alpha", events))
        await core.start()
        await core.stop()
        assert core.health_report() == {"core": "down", "alpha": "stopped"}

    async def test_lower_priority_starts_first(self):
        events: list[str] = []
        core = Core()
        core.register(RecordingSubsystem("late", events), priority=200)
        core.register(RecordingSubsystem("early", events), priority=10)
        await core.start()
        assert events == ["start:early", "start:late"]
        await core.stop()

    async def test_shutdown_is_reverse_order(self):
        events: list[str] = []
        core = Core()
        core.register(RecordingSubsystem("early", events), priority=10)
        core.register(RecordingSubsystem("late", events), priority=200)
        await core.start()
        await core.stop()
        assert events == [
            "start:early",
            "start:late",
            "stop:late",
            "stop:early",
        ]

    async def test_failing_subsystem_aborts_startup(self):
        events: list[str] = []
        core = Core()
        core.register(RecordingSubsystem("alpha", events), priority=10)
        core.register(FailingSubsystem(), priority=20)
        with pytest.raises(LifecycleError, match="failed to start"):
            await core.start()
        assert core.health_report()["failing"] == "down"

    async def test_already_started_subsystems_are_stopped_on_failure(self):
        events: list[str] = []
        core = Core()
        core.register(RecordingSubsystem("alpha", events), priority=10)
        core.register(FailingSubsystem(), priority=20)
        with pytest.raises(LifecycleError):
            await core.start()
        assert "stop:alpha" in events

    async def test_registering_after_start_is_rejected(self):
        events: list[str] = []
        core = Core()
        core.register(RecordingSubsystem("alpha", events))
        await core.start()
        with pytest.raises(LifecycleError, match="after startup"):
            core.register(RecordingSubsystem("beta", events))
        await core.stop()

    async def test_double_start_is_rejected(self):
        events: list[str] = []
        core = Core()
        core.register(RecordingSubsystem("alpha", events))
        await core.start()
        with pytest.raises(LifecycleError, match="already started"):
            await core.start()
        await core.stop()

    async def test_stop_is_idempotent(self):
        events: list[str] = []
        core = Core()
        core.register(RecordingSubsystem("alpha", events))
        await core.start()
        await core.stop()
        await core.stop()
        assert events.count("stop:alpha") == 1

    async def test_stop_before_start_is_safe(self):
        core = Core()
        await core.stop()
        assert core.health_report() == {"core": "down"}
