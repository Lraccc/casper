"""Text-to-speech.

The synth is Kokoro, through the **ONNX** route: `kokoro_onnx`, which runs
on ONNX Runtime and pulls no PyTorch into the install. The phonemisation
is espeak, through `phonemizer` and the bundled espeak-ng — so `misaki`
is not needed either, and nothing here drags `torch` in.

The import is inside the adapter, so importing `casper.voice` works with
none of the voice extras installed.

**The model files are not downloaded here.** `kokoro-v1.0.onnx` and
`voices-v1.0.bin` are placed by the owner; the adapter is told where they
are.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import AsyncIterator, Protocol

from .audio_io import OUTPUT_SAMPLE_RATE
from .errors import VoiceError

logger = logging.getLogger("casper.voice.tts")


@dataclass(frozen=True, slots=True)
class AudioChunk:
    """A piece of synthesised audio."""

    pcm_bytes: bytes
    sample_rate: int = OUTPUT_SAMPLE_RATE
    is_final: bool = False


class TextToSpeech(Protocol):
    """Something that turns text into audio."""

    def synthesize(
        self, text: str, voice: str | None = None, speed: float = 1.0
    ) -> AsyncIterator[AudioChunk]: ...


class KokoroOnnxTTS:
    """The real synth, through `kokoro_onnx`.

    The voice names are Kokoro's own (`am_michael`, `bm_george`, ...).
    """

    def __init__(
        self,
        *,
        model_path: str,
        voices_path: str,
        voice: str = "am_michael",
        speed: float = 1.0,
        lang: str = "en-us",
    ) -> None:
        """Bind the synth to the model files and the voice to use."""
        self._model_path = model_path
        self._voices_path = voices_path
        self._voice = voice
        self._speed = speed
        self._lang = lang
        self._kokoro = None

    def load(self) -> None:
        """Load the model. This is where the dependency is needed."""
        if self._kokoro is not None:
            return
        try:
            from kokoro_onnx import Kokoro
        except ImportError as exc:
            raise VoiceError(
                "the kokoro-onnx package is not installed",
                hint="install CASPER with the [voice] extra",
            ) from exc
        try:
            self._kokoro = Kokoro(self._model_path, self._voices_path)
        except Exception as exc:
            raise VoiceError(
                f"the speech model could not be loaded: {exc}",
                hint="check the model files are readable",
            ) from exc

    async def synthesize(
        self, text: str, voice: str | None = None, speed: float = 1.0
    ) -> AsyncIterator[AudioChunk]:
        """Synthesise one piece of text."""
        self.load()
        assert self._kokoro is not None
        if not text.strip():
            return
        chosen = voice or self._voice
        rate = speed if speed else self._speed
        try:
            samples, sample_rate = await asyncio.to_thread(
                self._kokoro.create,
                text,
                voice=chosen,
                speed=rate,
                lang=self._lang,
            )
        except Exception as exc:
            raise VoiceError(
                f"the speech could not be synthesised: {exc}",
                hint="the voice name may be wrong, or the model may be missing",
            ) from exc
        pcm = _to_pcm16(samples)
        if not pcm:
            return
        yield AudioChunk(pcm_bytes=pcm, sample_rate=int(sample_rate), is_final=True)


class NullTTS:
    """A synth that produces no audio.

    This is the text-only fallback: the answer is still produced, and
    still returned as text, so nothing is lost when there is no synth.
    """

    async def synthesize(
        self, text: str, voice: str | None = None, speed: float = 1.0
    ) -> AsyncIterator[AudioChunk]:
        """Produce nothing."""
        return
        yield  # pragma: no cover - makes this an async generator


def _to_pcm16(samples) -> bytes:
    """Float samples in -1 to 1 as 16-bit little-endian PCM."""
    import array

    data = array.array("h")
    for sample in samples:
        value = int(max(-1.0, min(1.0, float(sample))) * 32767)
        data.append(value)
    return data.tobytes()


__all__ = ["AudioChunk", "KokoroOnnxTTS", "NullTTS", "TextToSpeech"]
