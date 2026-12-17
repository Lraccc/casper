"""Microphone capture and speaker playback.

The hardware is behind two protocols so the pipeline can be tested with
fake PCM bytes and no sound card. `SoundDeviceAudio` is the real adapter;
`sounddevice` is imported inside it, so importing this module — and
therefore importing `casper.voice` — works with none of the voice extras
installed.

**The formats are fixed.** Input is 16 kHz, 16-bit, mono PCM. That is what
the speech models want, and converting would mean resampling on the hot
path. Output is 24 kHz, 16-bit, mono PCM, which is what the Kokoro model
produces.
"""

from __future__ import annotations

import asyncio
import logging
from typing import AsyncIterator, Protocol

from .errors import VoiceError

logger = logging.getLogger("casper.voice.audio")

#: The rate the speech models want.
INPUT_SAMPLE_RATE = 16000
INPUT_SAMPLE_WIDTH = 2
INPUT_CHANNELS = 1

#: The rate the Kokoro model produces.
OUTPUT_SAMPLE_RATE = 24000
OUTPUT_SAMPLE_WIDTH = 2
OUTPUT_CHANNELS = 1

#: 80 ms of audio — the frame size openWakeWord expects.
FRAME_SAMPLES = 1280
FRAME_BYTES = FRAME_SAMPLES * INPUT_SAMPLE_WIDTH

#: How much audio to keep before the wake word, so the first syllable of
#: the request is not clipped.
PRE_ROLL_SECONDS = 0.5
PRE_ROLL_BYTES = int(INPUT_SAMPLE_RATE * PRE_ROLL_SECONDS) * INPUT_SAMPLE_WIDTH


class AudioInputDevice(Protocol):
    """A microphone."""

    async def start_capture(self) -> None: ...

    async def stop_capture(self) -> None: ...

    def read_chunk(self, block_size: int = FRAME_BYTES) -> bytes: ...

    @property
    def is_active(self) -> bool: ...


class AudioOutputDevice(Protocol):
    """A speaker."""

    async def play_pcm_stream(
        self, chunk_stream: AsyncIterator[bytes], sample_rate: int = OUTPUT_SAMPLE_RATE
    ) -> None: ...

    def stop_playback(self) -> None: ...

    @property
    def is_playing(self) -> bool: ...


class SoundDeviceAudio:
    """The real microphone and speaker, through `sounddevice`.

    The import is inside the methods: this class is usable as a type
    without the dependency, and the dependency is only needed when the
    hardware is actually opened.
    """

    def __init__(
        self,
        *,
        input_device: int | str | None = None,
        output_device: int | str | None = None,
    ) -> None:
        """Bind to a device. `None` means the OS default."""
        self._input_device = input_device
        self._output_device = output_device
        self._input_stream = None
        self._output_stream = None
        self._playing = False

    def _module(self):
        """The `sounddevice` module, imported on demand."""
        try:
            import sounddevice
        except ImportError as exc:
            raise VoiceError(
                "the sounddevice package is not installed",
                hint="install CASPER with the [voice] extra",
            ) from exc
        return sounddevice

    def has_microphone(self) -> bool:
        """Whether a microphone exists at all."""
        try:
            sounddevice = self._module()
            devices = sounddevice.query_devices()
        except Exception as exc:
            logger.info(
                "the audio devices could not be listed",
                extra={"context": {"error": str(exc)}},
            )
            return False
        return any(device.get("max_input_channels", 0) > 0 for device in devices)

    async def start_capture(self) -> None:
        """Open the microphone."""
        sounddevice = self._module()
        try:
            self._input_stream = sounddevice.RawInputStream(
                samplerate=INPUT_SAMPLE_RATE,
                blocksize=FRAME_SAMPLES,
                dtype="int16",
                channels=INPUT_CHANNELS,
                device=self._input_device,
            )
            self._input_stream.start()
        except Exception as exc:
            self._input_stream = None
            raise VoiceError(
                f"the microphone could not be opened: {exc}",
                hint="check the microphone is connected and not in use",
            ) from exc

    async def stop_capture(self) -> None:
        """Close the microphone."""
        stream = self._input_stream
        self._input_stream = None
        if stream is None:
            return
        try:
            stream.stop()
            stream.close()
        except Exception as exc:
            logger.info(
                "the microphone did not close cleanly",
                extra={"context": {"error": str(exc)}},
            )

    def read_chunk(self, block_size: int = FRAME_BYTES) -> bytes:
        """One block of PCM. Blocks until the block is full."""
        if self._input_stream is None:
            raise VoiceError(
                "the microphone is not open",
                hint="call start_capture() first",
            )
        try:
            data, _ = self._input_stream.read(block_size)
        except Exception as exc:
            raise VoiceError(
                f"the microphone read failed: {exc}",
                hint="check the microphone is still connected",
            ) from exc
        return bytes(data)

    @property
    def is_active(self) -> bool:
        """Whether the microphone is open."""
        return self._input_stream is not None

    async def play_pcm_stream(
        self, chunk_stream: AsyncIterator[bytes], sample_rate: int = OUTPUT_SAMPLE_RATE
    ) -> None:
        """Play a stream of PCM chunks."""
        sounddevice = self._module()
        stream = None
        self._playing = True
        try:
            stream = sounddevice.RawOutputStream(
                samplerate=sample_rate,
                dtype="int16",
                channels=OUTPUT_CHANNELS,
                device=self._output_device,
            )
            stream.start()
            async for chunk in chunk_stream:
                if not chunk:
                    continue
                await asyncio.to_thread(stream.write, chunk)
        except Exception as exc:
            raise VoiceError(
                f"the speaker could not play the audio: {exc}",
                hint="check the speaker is connected and not in use",
            ) from exc
        finally:
            self._playing = False
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception as exc:
                    logger.info(
                        "the speaker did not close cleanly",
                        extra={"context": {"error": str(exc)}},
                    )

    def stop_playback(self) -> None:
        """Stop the audio that is playing now."""
        self._playing = False

    @property
    def is_playing(self) -> bool:
        """Whether audio is being played."""
        return self._playing


class NullAudioOutput:
    """A speaker that discards the audio.

    This is what runs when there is no sound card: the answer is still
    synthesised and still returned as text, so nothing is lost.
    """

    def __init__(self) -> None:
        self._playing = False

    async def play_pcm_stream(
        self, chunk_stream: AsyncIterator[bytes], sample_rate: int = OUTPUT_SAMPLE_RATE
    ) -> None:
        """Consume the audio and throw it away."""
        self._playing = True
        try:
            async for _chunk in chunk_stream:
                pass
        finally:
            self._playing = False

    def stop_playback(self) -> None:
        """Nothing is playing."""
        self._playing = False

    @property
    def is_playing(self) -> bool:
        """Whether audio is being played."""
        return self._playing


__all__ = [
    "AudioInputDevice",
    "AudioOutputDevice",
    "FRAME_BYTES",
    "FRAME_SAMPLES",
    "INPUT_SAMPLE_RATE",
    "OUTPUT_SAMPLE_RATE",
    "NullAudioOutput",
    "PRE_ROLL_BYTES",
    "SoundDeviceAudio",
]
