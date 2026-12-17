"""Speech-to-text.

`faster-whisper` transcribes locally, on the CPU, with no network call.
The import is inside the adapter, so importing `casper.voice` works with
none of the voice extras installed.

The model files are downloaded by `faster-whisper` on first use. That is a
one-time cost the owner accepts by installing the extra; nothing here
triggers it implicitly.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import AsyncIterator, Protocol

from .errors import VoiceError

logger = logging.getLogger("casper.voice.stt")


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    """What was said."""

    text: str
    language: str
    confidence: float
    duration_seconds: float


class SpeechToText(Protocol):
    """Something that turns audio into text."""

    async def transcribe(
        self, pcm_data: bytes, sample_rate: int = 16000
    ) -> TranscriptionResult: ...

    async def transcribe_stream(
        self, pcm_stream: AsyncIterator[bytes]
    ) -> AsyncIterator[str]: ...


class FasterWhisperSTT:
    """The real transcriber, through `faster-whisper`.

    The model is loaded on first use rather than in the constructor: a
    subsystem that is constructed but never used should not pay for a model
    it will not speak to.
    """

    def __init__(
        self,
        *,
        model_size: str = "small.en",
        device: str = "cpu",
        compute_type: str = "int8",
        vad_filter: bool = True,
    ) -> None:
        """Bind the transcriber to a model and a compute backend."""
        self._model_size = model_size
        self._device = device
        self._compute_type = compute_type
        self._vad_filter = vad_filter
        self._model = None

    def load(self) -> None:
        """Load the model. This is where the dependency is needed."""
        if self._model is not None:
            return
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise VoiceError(
                "the faster-whisper package is not installed",
                hint="install CASPER with the [voice] extra",
            ) from exc
        try:
            self._model = WhisperModel(
                self._model_size,
                device=self._device,
                compute_type=self._compute_type,
            )
        except Exception as exc:
            raise VoiceError(
                f"the speech model could not be loaded: {exc}",
                hint="the model files may be missing or unreadable",
            ) from exc

    async def transcribe(
        self, pcm_data: bytes, sample_rate: int = 16000
    ) -> TranscriptionResult:
        """Transcribe one buffer of PCM audio."""
        self.load()
        assert self._model is not None
        if not pcm_data:
            return TranscriptionResult(
                text="", language="en", confidence=0.0, duration_seconds=0.0
            )
        audio = _to_float32(pcm_data)
        try:
            segments, info = await asyncio.to_thread(
                self._model.transcribe,
                audio,
                language="en",
                vad_filter=self._vad_filter,
            )
            pieces = list(segments)
        except Exception as exc:
            raise VoiceError(
                f"the speech could not be transcribed: {exc}",
                hint="the audio may be the wrong format",
            ) from exc
        text = " ".join(segment.text.strip() for segment in pieces).strip()
        duration = float(getattr(info, "duration", 0.0) or 0.0)
        confidence = _average_confidence(pieces)
        return TranscriptionResult(
            text=text,
            language=str(getattr(info, "language", "en") or "en"),
            confidence=confidence,
            duration_seconds=duration,
        )

    async def transcribe_stream(
        self, pcm_stream: AsyncIterator[bytes]
    ) -> AsyncIterator[str]:
        """Transcribe a stream, one complete utterance at a time."""
        buffer = bytearray()
        async for chunk in pcm_stream:
            buffer.extend(chunk)
            # Only a chunk that ends on a pause is a complete utterance.
            if not _ends_on_pause(chunk):
                continue
            result = await self.transcribe(bytes(buffer))
            buffer.clear()
            if result.text:
                yield result.text
        if buffer:
            result = await self.transcribe(bytes(buffer))
            if result.text:
                yield result.text


def _to_float32(pcm_data: bytes) -> list[float]:
    """16-bit PCM as floats in the range -1 to 1.

    `array` is the standard library's way to read a byte string as 16-bit
    signed samples, and it avoids a numpy dependency here.
    """
    import array

    samples = array.array("h")
    usable = len(pcm_data) - (len(pcm_data) % 2)
    samples.frombytes(pcm_data[:usable])
    if not samples.itemsize == 2:
        raise VoiceError(
            "the audio samples are not 16-bit",
            hint="the microphone must produce 16-bit PCM",
        )
    return [sample / 32768.0 for sample in samples]


def _average_confidence(segments) -> float:
    """The mean probability over the segments, or zero when there are none."""
    probabilities = [
        float(getattr(segment, "avg_logprob", 0.0) or 0.0) for segment in segments
    ]
    if not probabilities:
        return 0.0
    return sum(probabilities) / len(probabilities)


def _ends_on_pause(chunk: bytes) -> bool:
    """Whether the chunk ends in near-silence, which ends an utterance."""
    import array

    usable = len(chunk) - (len(chunk) % 2)
    if usable == 0:
        return False
    samples = array.array("h")
    samples.frombytes(chunk[:usable])
    tail = samples[-int(len(samples) * 0.2) :]
    if not tail:
        return False
    peak = max(abs(sample) for sample in tail)
    return peak < 800


__all__ = ["FasterWhisperSTT", "SpeechToText", "TranscriptionResult"]
