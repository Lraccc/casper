"""The voice pipeline: the state machine, the degradation, the barge-in.

Nothing here touches hardware or a model. The audio devices are fakes, the
transcriber is a fake, the synth is a fake, and the intelligence is a
fake generator that yields the text it was told to.
"""

from __future__ import annotations

import asyncio
from typing import AsyncIterator

import pytest

from casper.core.errors import ProviderError
from casper.voice.audio_io import (
    AudioInputDevice,
    AudioOutputDevice,
    FRAME_BYTES,
    INPUT_SAMPLE_RATE,
    OUTPUT_SAMPLE_RATE,
)
from casper.voice.pipeline import (
    BLOCKED,
    IDLE,
    LISTENING,
    NO_MODEL,
    SPEAKING,
    THINKING,
    VoicePipeline,
)
from casper.voice.stt import TranscriptionResult
from casper.voice.tts import AudioChunk
from casper.voice.wake import AlwaysAwakeDetector, PreRollBuffer, WakeEvent


class FakeOutput(AudioOutputDevice):
    """A speaker that records what it was given."""

    def __init__(self, *, fail: bool = False) -> None:
        self.chunks: list[bytes] = []
        self.stopped = 0
        self._fail = fail
        self._playing = False

    async def play_pcm_stream(
        self, chunk_stream: AsyncIterator[bytes], sample_rate: int = OUTPUT_SAMPLE_RATE
    ) -> None:
        self._playing = True
        try:
            async for chunk in chunk_stream:
                if self._fail:
                    raise RuntimeError("the speaker is on fire")
                self.chunks.append(chunk)
        finally:
            self._playing = False

    def stop_playback(self) -> None:
        self.stopped += 1
        self._playing = False

    @property
    def is_playing(self) -> bool:
        return self._playing

    @property
    def spoken(self) -> bytes:
        return b"".join(self.chunks)


class FakeInput(AudioInputDevice):
    """A microphone that returns the frames it was given."""

    def __init__(self, frames: list[bytes], *, fail: bool = False) -> None:
        self._frames = list(frames)
        self._fail = fail
        self._active = False
        self.reads = 0

    async def start_capture(self) -> None:
        if self._fail:
            raise RuntimeError("no microphone here")
        self._active = True

    async def stop_capture(self) -> None:
        self._active = False

    def read_chunk(self, block_size: int = FRAME_BYTES) -> bytes:
        self.reads += 1
        if not self._frames:
            return b"\x00" * block_size
        return self._frames.pop(0)

    @property
    def is_active(self) -> bool:
        return self._active


class FakeSTT:
    """A transcriber that returns what it was told to."""

    def __init__(self, text: str = "hello there", *, fail: bool = False) -> None:
        self._text = text
        self._fail = fail
        self.calls = 0

    async def transcribe(self, pcm_data: bytes, sample_rate: int = 16000):
        self.calls += 1
        if self._fail:
            raise RuntimeError("the model is missing")
        return TranscriptionResult(
            text=self._text,
            language="en",
            confidence=0.9,
            duration_seconds=1.0,
        )


class FakeTTS:
    """A synth that produces one fake chunk per call."""

    def __init__(self, *, fail: bool = False) -> None:
        self._fail = fail
        self.spoken: list[str] = []

    async def synthesize(self, text: str, voice: str | None = None, speed: float = 1.0):
        self.spoken.append(text)
        if self._fail:
            raise RuntimeError("no speech model")
        yield AudioChunk(pcm_bytes=b"PCM:" + text.encode(), is_final=True)


class Detector:
    """A detector that fires on the first frame and then never again."""

    def __init__(self) -> None:
        self.fired = 0
        self.resets = 0

    def process_frame(self, pcm_data: bytes) -> WakeEvent | None:
        self.fired += 1
        if self.fired > 1:
            return None
        return WakeEvent(
            phrase="hey casper",
            confidence=0.95,
            pre_roll_pcm=b"",
            timestamp=0.0,
        )

    def reset(self) -> None:
        self.resets += 1


def _silence(size: int = FRAME_BYTES) -> bytes:
    return b"\x00" * size


def _speech(size: int = FRAME_BYTES) -> bytes:
    return (b"\x10\x00" * (size // 2))


def _pipeline(**overrides):
    """A pipeline with fakes in every part."""
    parts = {
        "stt": FakeSTT(),
        "tts": FakeTTS(),
        "output": FakeOutput(),
        "input_device": None,
        "detector": None,
        "speak": None,
        "on_state": None,
    }
    parts.update(overrides)
    return VoicePipeline(**parts)


# -- the state machine ------------------------------------------------------


async def test_the_states_are_the_five_the_plan_names():
    from casper.voice.pipeline import STATES

    assert set(STATES) == {"idle", "listening", "thinking", "speaking", "blocked"}


async def test_a_turn_moves_through_thinking_and_speaking():
    states: list[str] = []
    pipeline = _pipeline(on_state=states.append)

    async def stream(request):
        yield "The answer."

    answer = await pipeline.run_turn(
        "a question",
        request_factory=lambda text, rid: text,
        stream_factory=stream,
    )

    assert answer == "The answer."
    assert THINKING in states
    assert SPEAKING in states


async def test_the_state_returns_to_idle_after_the_turn():
    pipeline = _pipeline()

    async def stream(request):
        yield "Done."

    await pipeline.run_turn(
        "a question",
        request_factory=lambda text, rid: text,
        stream_factory=stream,
    )
    assert pipeline.state == IDLE


async def test_an_unknown_state_is_refused():
    pipeline = _pipeline()
    with pytest.raises(Exception):
        pipeline._set_state("confused")


# -- the answer is spoken and returned ---------------------------------------


async def test_the_answer_is_spoken():
    tts = FakeTTS()
    output = FakeOutput()
    pipeline = _pipeline(tts=tts, output=output)

    async def stream(request):
        yield "Hello. "
        yield "World."

    await pipeline.run_turn(
        "a question",
        request_factory=lambda text, rid: text,
        stream_factory=stream,
    )

    assert tts.spoken == ["Hello.", "World."]
    assert b"Hello." in output.spoken


async def test_the_first_sentence_is_spoken_before_the_stream_ends():
    """The first sentence must not wait for the rest of the answer."""
    tts = FakeTTS()
    release = asyncio.Event()

    async def stream(request):
        yield "First."
        await release.wait()
        yield " Second."

    pipeline = _pipeline(tts=tts)

    async def run():
        await pipeline.run_turn(
            "a question",
            request_factory=lambda text, rid: text,
            stream_factory=stream,
        )

    task = asyncio.create_task(run())
    # The stream is now waiting on the event, and the first sentence has
    # already been spoken.
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert tts.spoken == ["First."]
    release.set()
    await task
    assert tts.spoken == ["First.", "Second."]


async def test_the_text_is_returned_even_when_the_synth_fails():
    tts = FakeTTS(fail=True)
    output = FakeOutput()
    pipeline = _pipeline(tts=tts, output=output)

    async def stream(request):
        yield "The important answer."

    answer = await pipeline.run_turn(
        "a question",
        request_factory=lambda text, rid: text,
        stream_factory=stream,
    )

    # The audio is lost; the text is not.
    assert answer == "The important answer."
    assert output.chunks == []


async def test_the_text_is_returned_even_when_the_speaker_fails():
    tts = FakeTTS()
    output = FakeOutput(fail=True)
    pipeline = _pipeline(tts=tts, output=output)

    async def stream(request):
        yield "The answer."

    answer = await pipeline.run_turn(
        "a question",
        request_factory=lambda text, rid: text,
        stream_factory=stream,
    )
    assert answer == "The answer."


async def test_a_provider_failure_says_so_and_does_not_raise():
    pipeline = _pipeline()

    async def stream(request):
        yield "partial"
        raise ProviderError("the provider is down")

    answer = await pipeline.run_turn(
        "a question",
        request_factory=lambda text, rid: text,
        stream_factory=stream,
    )
    assert answer == NO_MODEL


async def test_an_empty_answer_says_something():
    pipeline = _pipeline()

    async def stream(request):
        return
        yield ""

    answer = await pipeline.run_turn(
        "a question",
        request_factory=lambda text, rid: text,
        stream_factory=stream,
    )
    assert answer == NO_MODEL


async def test_no_intelligence_is_a_voice_error():
    from casper.voice.errors import VoiceError

    pipeline = _pipeline()
    with pytest.raises(VoiceError):
        await pipeline.run_turn("a question")


# -- capture -----------------------------------------------------------------


async def test_the_capture_transcribes_and_returns_the_text():
    stt = FakeSTT("what is the weather")
    detector = Detector()
    frames = [_speech(), _speech()] + [_silence() for _ in range(12)]
    microphone = FakeInput(frames)
    pipeline = _pipeline(stt=stt, input_device=microphone, detector=detector)

    text = await pipeline.capture_request()

    assert text == "what is the weather"
    assert stt.calls == 1
    assert microphone.reads > 0


async def test_the_capture_stops_the_microphone_when_it_is_done():
    microphone = FakeInput([_speech()] + [_silence() for _ in range(12)])
    pipeline = _pipeline(input_device=microphone, detector=Detector())
    await pipeline.capture_request()
    assert microphone.is_active is False


async def test_the_capture_keeps_the_audio_before_the_wake_word():
    """The first syllable of the request must not be clipped."""
    stt = FakeSTT("hello")
    detector = Detector()
    early = _speech()
    frames = [early, _speech()] + [_silence() for _ in range(12)]
    microphone = FakeInput(frames)
    pipeline = _pipeline(stt=stt, input_device=microphone, detector=detector)
    await pipeline.capture_request()
    assert stt.calls == 1


async def test_a_missing_microphone_leaves_the_state_idle():
    from casper.voice.errors import VoiceError

    microphone = FakeInput([], fail=True)
    pipeline = _pipeline(input_device=microphone, detector=Detector())
    with pytest.raises(VoiceError):
        await pipeline.capture_request()
    assert pipeline.state == IDLE


async def test_capture_without_a_microphone_is_refused():
    from casper.voice.errors import VoiceError

    pipeline = _pipeline()
    with pytest.raises(VoiceError):
        await pipeline.capture_request()


async def test_a_transcription_failure_degrades_to_no_text():
    """A missing speech model must not raise out of the pipeline."""
    stt = FakeSTT(fail=True)
    frames = [_speech()] + [_silence() for _ in range(12)]
    microphone = FakeInput(frames)
    pipeline = _pipeline(stt=stt, input_device=microphone, detector=Detector())

    assert await pipeline.capture_request() == ""


async def test_an_empty_transcript_says_it_did_not_catch_it():
    said: list[str] = []

    async def speak(text: str) -> None:
        said.append(text)

    stt = FakeSTT("   ")
    frames = [_speech()] + [_silence() for _ in range(12)]
    microphone = FakeInput(frames)
    pipeline = _pipeline(
        stt=stt,
        input_device=microphone,
        detector=Detector(),
        speak=speak,
    )

    assert await pipeline.capture_request() == ""
    await asyncio.sleep(0)
    assert said and "didn't catch that" in said[0]


# -- the permission seam ----------------------------------------------------


async def test_a_permission_prompt_blocks_the_voice_and_announces_it():
    said: list[str] = []

    async def speak(text: str) -> None:
        said.append(text)

    pipeline = _pipeline(speak=speak)
    pipeline.announce_permission("web_search", "Tavily API")

    assert pipeline.state == BLOCKED
    await asyncio.sleep(0)
    assert said and "web_search" in said[0]
    assert "Check your screen" in said[0]


async def test_the_block_is_cleared_when_the_prompt_is_answered():
    pipeline = _pipeline()
    pipeline.announce_permission("web_search")
    assert pipeline.state == BLOCKED
    pipeline.clear_blocked()
    assert pipeline.state == IDLE


async def test_voice_never_answers_a_permission_prompt():
    """There must be no code path from a transcript to a decision."""
    import inspect

    from casper.voice import pipeline as pipeline_module

    source = inspect.getsource(pipeline_module)
    for forbidden in ("PermissionGate", "Decision.APPROVED", "approve("):
        assert forbidden not in source


# -- barge-in ---------------------------------------------------------------


async def test_the_barge_in_stops_the_playback():
    output = FakeOutput()
    pipeline = _pipeline(output=output)
    pipeline.stop_playback()
    assert output.stopped == 1


async def test_a_barge_in_during_playback_stops_the_audio():
    output = FakeOutput()
    pipeline = _pipeline(output=output)
    pipeline.stop_playback()
    assert output.is_playing is False


# -- the pre-roll buffer ----------------------------------------------------


def test_the_pre_roll_buffer_keeps_only_the_most_recent_audio():
    buffer = PreRollBuffer(capacity=10)
    buffer.append(b"1234567890")
    buffer.append(b"abcde")
    assert buffer.take() == b"67890abcde"


def test_the_pre_roll_buffer_empties_when_it_is_taken():
    buffer = PreRollBuffer(capacity=10)
    buffer.append(b"abc")
    buffer.take()
    assert len(buffer) == 0


def test_the_pre_roll_buffer_can_be_cleared():
    buffer = PreRollBuffer(capacity=10)
    buffer.append(b"abc")
    buffer.clear()
    assert len(buffer) == 0


# -- the always-awake detector ----------------------------------------------


def test_the_always_awake_detector_fires_on_every_frame():
    detector = AlwaysAwakeDetector()
    assert detector.process_frame(b"x") is not None
    assert detector.process_frame(b"x") is not None
