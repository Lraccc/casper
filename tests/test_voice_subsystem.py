"""The voice subsystem and the adapters.

The adapters are checked for the thing that matters: they import their
optional dependency *inside* themselves, and they say so plainly when it
is missing. The subsystem is checked for the degradation paths — a missing
dependency, a missing microphone and a missing model are all "text only",
not a crash.
"""

from __future__ import annotations

import sys
from typing import AsyncIterator

import pytest

from casper.core.config import UserSettings
from casper.core.events import EventBus
from casper.core.models import Request, Source
from casper.voice import VoiceSubsystem
from casper.voice.audio_io import (
    INPUT_SAMPLE_RATE,
    OUTPUT_SAMPLE_RATE,
    NullAudioOutput,
    SoundDeviceAudio,
)
from casper.voice.errors import VoiceError
from casper.voice.pipeline import IDLE, LISTENING, SPEAKING, THINKING
from casper.voice.stt import FasterWhisperSTT
from casper.voice.tts import KokoroOnnxTTS, NullTTS
from casper.voice.wake import OpenWakeWordDetector


class FakeIntelligence:
    """A central intelligence that yields the text it was given."""

    def __init__(self, answer: str = "The answer.") -> None:
        self.answer = answer
        self.requests: list[Request] = []

    async def stream(self, request: Request) -> AsyncIterator[str]:
        self.requests.append(request)
        yield self.answer


# -- the package -------------------------------------------------------------


def test_importing_the_package_pulls_in_no_voice_dependency():
    """The heavy dependencies must be lazy."""
    import casper.voice  # noqa: F401

    for module in (
        "faster_whisper",
        "kokoro_onnx",
        "openwakeword",
        "sounddevice",
        "torch",
        "misaki",
        "kokoro",
    ):
        assert module not in sys.modules


def test_the_package_exports_the_subsystem():
    from casper.voice import VoiceSubsystem as Exported

    assert Exported is VoiceSubsystem
    assert VoiceSubsystem.name == "voice"


def test_the_subsystem_satisfies_the_subsystem_protocol():
    from casper.core.lifecycle import Subsystem

    subsystem = VoiceSubsystem(settings=UserSettings(), bus=EventBus())
    assert isinstance(subsystem, Subsystem)


# -- the state ---------------------------------------------------------------


def test_the_state_is_one_of_the_five():
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=EventBus())
    assert subsystem.state in ("idle", "listening", "thinking", "speaking", "blocked")


def test_a_fresh_subsystem_is_idle_and_unavailable():
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=EventBus())
    assert subsystem.state == IDLE
    assert subsystem.available is False


async def test_the_state_is_published_on_the_bus():
    bus = EventBus()
    queue = bus.subscribe()
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=bus)
    subsystem._set_state(THINKING)
    event = await asyncio_wait(queue)
    assert event.type == "voice.state"
    assert event.data == {"state": THINKING}


async def asyncio_wait(queue):
    import asyncio

    return await asyncio.wait_for(queue.get(), timeout=2.0)


async def test_every_transition_is_published():
    bus = EventBus()
    queue = bus.subscribe()
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=bus)
    for state in (LISTENING, THINKING, SPEAKING, IDLE):
        subsystem._set_state(state)
    seen = []
    for _ in range(4):
        seen.append((await asyncio_wait(queue)).data["state"])
    assert seen == [LISTENING, THINKING, SPEAKING, IDLE]


async def test_the_same_state_is_not_published_twice():
    bus = EventBus()
    queue = bus.subscribe()
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=bus)
    subsystem._set_state(THINKING)
    subsystem._set_state(THINKING)
    event = await asyncio_wait(queue)
    assert event.data["state"] == THINKING
    assert queue.empty()


# -- the request path --------------------------------------------------------


async def test_a_voice_request_carries_the_voice_source():
    intelligence = FakeIntelligence()
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=EventBus())
    subsystem.bind(intelligence=intelligence)
    subsystem._pipeline = _fake_pipeline()

    await subsystem.handle_request("what is the weather")

    assert len(intelligence.requests) == 1
    request = intelligence.requests[0]
    assert request.source is Source.VOICE
    assert request.text == "what is the weather"


async def test_the_answer_is_returned_as_text():
    intelligence = FakeIntelligence("It is raining.")
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=EventBus())
    subsystem.bind(intelligence=intelligence)
    subsystem._pipeline = _fake_pipeline()

    answer = await subsystem.handle_request("what is the weather")
    assert answer == "It is raining."


async def test_an_empty_request_is_not_asked():
    intelligence = FakeIntelligence()
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=EventBus())
    subsystem.bind(intelligence=intelligence)
    subsystem._pipeline = _fake_pipeline()

    assert await subsystem.handle_request("   ") == ""
    assert intelligence.requests == []


async def test_a_request_without_an_intelligence_is_a_voice_error():
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=EventBus())
    subsystem._pipeline = _fake_pipeline()
    with pytest.raises(VoiceError):
        await subsystem.handle_request("hello")


async def test_the_request_carries_the_conversation_id():
    intelligence = FakeIntelligence()
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=EventBus())
    subsystem.bind(intelligence=intelligence, conversation_id="conv-1")
    subsystem._pipeline = _fake_pipeline()

    await subsystem.handle_request("hello")
    assert intelligence.requests[0].conversation_id == "conv-1"


def _fake_pipeline():
    """A pipeline with fakes in it."""
    from tests.test_voice_pipeline import _pipeline

    return _pipeline()


# -- the degradation paths ---------------------------------------------------


async def test_a_disabled_voice_does_not_start():
    bus = EventBus()
    subsystem = VoiceSubsystem(
        settings=UserSettings(voice_enabled=False), bus=bus
    )
    await subsystem.start()
    assert subsystem.available is False
    assert subsystem.state == IDLE


async def test_a_missing_microphone_leaves_the_voice_text_only():
    """A machine with no sound card must still start CASPER."""
    bus = EventBus()
    subsystem = VoiceSubsystem(settings=UserSettings(voice_enabled=True), bus=bus)
    subsystem._audio = None
    # The build fails, and the failure is swallowed: voice is text only.
    await subsystem.start()
    assert subsystem.available is False
    assert subsystem.state == IDLE


async def test_stopping_the_voice_clears_it():
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=EventBus())
    subsystem._available = True
    await subsystem.stop()
    assert subsystem.available is False
    assert subsystem.state == IDLE


async def test_the_push_to_talk_trigger_is_recorded():
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=EventBus())
    subsystem.trigger_push_to_talk()
    assert subsystem._push_to_talk is True


async def test_the_listening_mode_can_be_switched():
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=EventBus())
    await subsystem.set_listening_mode(False)
    assert subsystem._push_to_talk is True
    await subsystem.set_listening_mode(True)
    assert subsystem._push_to_talk is False


# -- the permission seam -----------------------------------------------------


async def test_a_permission_prompt_is_announced_and_never_answered():
    from tests.test_voice_pipeline import _pipeline

    said: list[str] = []

    async def speak(text: str) -> None:
        said.append(text)

    subsystem = VoiceSubsystem(settings=UserSettings(), bus=EventBus())
    subsystem._pipeline = _pipeline(speak=speak)
    subsystem.announce_permission("write_file", "/etc/passwd")

    await asyncio_wait_sleep()
    assert said
    assert "write_file" in said[0]


async def asyncio_wait_sleep():
    import asyncio

    await asyncio.sleep(0)


def test_there_is_no_approval_path_in_the_voice_package():
    """The whole package must not be able to approve anything."""
    import pathlib

    import casper.voice

    root = pathlib.Path(casper.voice.__file__).parent
    for path in root.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        for forbidden in ("PermissionGate", "Decision.APPROVED", "PermissionDecision"):
            assert forbidden not in source, f"{path.name} mentions {forbidden}"


async def test_a_pending_prompt_on_the_bus_is_announced():
    """The voice sees a prompt and says so. It never answers it."""
    bus = EventBus()
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=bus)
    said: list[str] = []

    async def speak(text: str) -> None:
        said.append(text)

    subsystem._pipeline = _fake_pipeline()
    subsystem._pipeline._speak = speak
    subsystem.watch_bus()
    await asyncio_wait_sleep()

    bus.emit(
        "permission.pending",
        {"tool": "web_search", "detail": "Tavily API"},
    )
    await asyncio_wait_sleep()
    await asyncio_wait_sleep()

    assert subsystem.state == "blocked"
    assert said
    assert "web_search" in said[0]


async def test_a_decision_on_the_bus_clears_the_block():
    bus = EventBus()
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=bus)
    subsystem._pipeline = _fake_pipeline()
    subsystem.watch_bus()
    await asyncio_wait_sleep()

    bus.emit("permission.pending", {"tool": "web_search", "detail": "Tavily"})
    await asyncio_wait_sleep()
    assert subsystem.state == "blocked"

    bus.emit("permission.decision", {"tool": "web_search", "decision": "approved"})
    await asyncio_wait_sleep()
    assert subsystem.state != "blocked"


async def test_the_watcher_stops_when_the_voice_stops():
    bus = EventBus()
    subsystem = VoiceSubsystem(settings=UserSettings(), bus=bus)
    subsystem.watch_bus()
    await asyncio_wait_sleep()
    await subsystem.stop()
    assert subsystem._watcher is None


# -- the adapters ------------------------------------------------------------


def test_the_stt_says_when_faster_whisper_is_missing():
    stt = FasterWhisperSTT()
    if "faster_whisper" in sys.modules:
        pytest.skip("faster-whisper is installed")
    with pytest.raises(VoiceError) as caught:
        stt.load()
    assert "faster-whisper" in str(caught.value)


def test_the_tts_says_when_kokoro_onnx_is_missing():
    tts = KokoroOnnxTTS(model_path="missing.onnx", voices_path="missing.bin")
    if "kokoro_onnx" in sys.modules:
        pytest.skip("kokoro-onnx is installed")
    with pytest.raises(VoiceError) as caught:
        tts.load()
    assert "kokoro-onnx" in str(caught.value)


def test_the_wake_detector_says_when_openwakeword_is_missing():
    detector = OpenWakeWordDetector()
    if "openwakeword" in sys.modules:
        pytest.skip("openwakeword is installed")
    with pytest.raises(VoiceError) as caught:
        detector.load()
    assert "openwakeword" in str(caught.value)


def test_the_audio_device_says_when_sounddevice_is_missing():
    audio = SoundDeviceAudio()
    if "sounddevice" in sys.modules:
        pytest.skip("sounddevice is installed")
    with pytest.raises(VoiceError) as caught:
        audio._module()
    assert "sounddevice" in str(caught.value)


async def test_the_null_tts_produces_nothing():
    chunks = [chunk async for chunk in NullTTS().synthesize("hello")]
    assert chunks == []


async def test_the_null_output_produces_nothing():
    async def stream():
        yield b"pcm"

    output = NullAudioOutput()
    await output.play_pcm_stream(stream())
    assert output.is_playing is False


def test_the_sample_rates_are_the_ones_the_models_want():
    assert INPUT_SAMPLE_RATE == 16000
    assert OUTPUT_SAMPLE_RATE == 24000


# -- the dependency list -----------------------------------------------------


def test_the_voice_extra_lists_no_torch():
    """The ONNX route must not pull PyTorch in."""
    import pathlib

    pyproject = pathlib.Path(__file__).resolve().parent.parent / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    voice_section = text.split("voice = [", 1)[1].split("]", 1)[0]
    for forbidden in ("torch", "kokoro\"", "kokoro'", "misaki", "spacy"):
        assert forbidden not in voice_section


def test_the_voice_extra_lists_the_onnx_tts():
    import pathlib

    pyproject = pathlib.Path(__file__).resolve().parent.parent / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    voice_section = text.split("voice = [", 1)[1].split("]", 1)[0]
    assert "kokoro-onnx" in voice_section
    assert "faster-whisper" in voice_section
    assert "openwakeword" in voice_section
    assert "sounddevice" in voice_section
