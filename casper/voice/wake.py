"""Wake-word detection.

CASPER listens for its name. The detector is behind a protocol so the
pipeline can be tested with a fake detector and no audio hardware.

**The pre-roll matters.** The wake word and the request are one breath:
"hey Casper, what is the weather". A detector that only hands over the
audio *after* the wake word drops the first syllable. So the ring buffer of
everything before the wake word is kept, and handed over with it.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Protocol

from .audio_io import PRE_ROLL_BYTES
from .errors import VoiceError

logger = logging.getLogger("casper.voice.wake")


@dataclass(frozen=True, slots=True)
class WakeEvent:
    """A wake word was heard."""

    phrase: str
    confidence: float
    pre_roll_pcm: bytes
    timestamp: float


class WakeWordDetector(Protocol):
    """Something that notices the wake word."""

    def process_frame(self, pcm_data: bytes) -> WakeEvent | None: ...

    def reset(self) -> None: ...


class PreRollBuffer:
    """A ring buffer of the audio just before the wake word.

    The buffer keeps a fixed number of bytes and drops the oldest, so the
    memory it uses does not grow with the length of the session.
    """

    def __init__(self, capacity: int = PRE_ROLL_BYTES) -> None:
        """Bind the buffer to a capacity in bytes."""
        self._capacity = capacity
        self._data = bytearray()

    def append(self, pcm_data: bytes) -> None:
        """Add audio to the buffer."""
        self._data.extend(pcm_data)
        if len(self._data) > self._capacity:
            del self._data[: len(self._data) - self._capacity]

    def take(self) -> bytes:
        """The buffered audio, and an empty buffer."""
        data = bytes(self._data)
        self._data.clear()
        return data

    def clear(self) -> None:
        """Throw the buffer away."""
        self._data.clear()

    def __len__(self) -> int:
        """How many bytes are buffered."""
        return len(self._data)


class OpenWakeWordDetector:
    """The real detector, through `openwakeword`.

    `openwakeword` is imported inside the constructor, so this class is
    usable as a type without the dependency. The model files are the
    bundled pre-trained ones unless a path is given; a custom "hey Casper"
    model is a path.
    """

    def __init__(
        self,
        *,
        threshold: float = 0.5,
        model_paths: list[str] | None = None,
    ) -> None:
        """Bind the detector to a threshold and, optionally, model files."""
        self._threshold = threshold
        self._model_paths = list(model_paths or [])
        self._model = None
        self._phrase = "hey casper"

    def load(self) -> None:
        """Load the model. This is where the dependency is needed."""
        if self._model is not None:
            return
        try:
            from openwakeword.model import Model
        except ImportError as exc:
            raise VoiceError(
                "the openwakeword package is not installed",
                hint="install CASPER with the [voice] extra",
            ) from exc
        try:
            self._model = (
                Model(wakeword_models=self._model_paths)
                if self._model_paths
                else Model()
            )
        except Exception as exc:
            raise VoiceError(
                f"the wake-word model could not be loaded: {exc}",
                hint="check the model files are readable",
            ) from exc

    def process_frame(self, pcm_data: bytes) -> WakeEvent | None:
        """One frame of audio. Returns the event when the wake word is heard."""
        self.load()
        assert self._model is not None
        try:
            scores = self._model.predict(pcm_data)
        except Exception as exc:
            raise VoiceError(
                f"the wake-word detector failed: {exc}",
                hint="the audio frame may be the wrong size",
            ) from exc
        if not scores:
            return None
        name, score = max(scores.items(), key=lambda item: item[1])
        if float(score) < self._threshold:
            return None
        return WakeEvent(
            phrase=str(name),
            confidence=float(score),
            pre_roll_pcm=b"",
            timestamp=time.time(),
        )

    def reset(self) -> None:
        """Forget the last detection, so the next one fires cleanly."""
        if self._model is None:
            return
        try:
            self._model.reset()
        except Exception as exc:
            logger.info(
                "the wake-word detector did not reset cleanly",
                extra={"context": {"error": str(exc)}},
            )


class AlwaysAwakeDetector:
    """A detector that fires on every frame.

    This is the push-to-talk path: the owner has already said they are
    ready, so there is no wake word to wait for.
    """

    def __init__(self, phrase: str = "push to talk") -> None:
        """Bind the detector to the phrase it reports."""
        self._phrase = phrase

    def process_frame(self, pcm_data: bytes) -> WakeEvent | None:
        """Fire on every frame."""
        return WakeEvent(
            phrase=self._phrase,
            confidence=1.0,
            pre_roll_pcm=b"",
            timestamp=time.time(),
        )

    def reset(self) -> None:
        """Nothing to reset."""


__all__ = [
    "AlwaysAwakeDetector",
    "OpenWakeWordDetector",
    "PreRollBuffer",
    "WakeEvent",
    "WakeWordDetector",
]
