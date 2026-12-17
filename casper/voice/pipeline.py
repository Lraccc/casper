"""The voice turn pipeline.

One turn is: listen -> transcribe -> ask the intelligence -> speak the
answer. This module owns the state machine that runs it, the barge-in
interruption, and the degradation paths when a piece is missing.

**The states are the contract with the HUD.** `voice.state` says what the
voice subsystem is doing, and the HUD renders that; it is a projection of
this state machine, not a second copy of it.

| State | Meaning |
|---|---|
| `idle` | Waiting for a wake word. |
| `listening` | Capturing the request. |
| `thinking` | The intelligence is answering. |
| `speaking` | The answer is being spoken. |
| `blocked` | Something needs the owner, and voice cannot supply it. |

**Voice never approves.** There is no path from a transcript to a
permission decision anywhere in this module, and there is deliberately no
hook that would let one be added. A permission prompt moves the state to
`blocked` and speaks a notice; the gate's own timeout is the only clock.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterator, Awaitable, Callable

from ..core.errors import CasperError
from ..core.logging import correlated, redact
from .audio_io import AudioInputDevice, AudioOutputDevice, PRE_ROLL_BYTES
from .errors import VoiceError
from .stt import SpeechToText
from .text_cleaner import clean_for_speech, split_complete
from .tts import TextToSpeech
from .wake import PreRollBuffer, WakeWordDetector

logger = logging.getLogger("casper.voice.pipeline")

#: The states the voice subsystem moves through.
IDLE = "idle"
LISTENING = "listening"
THINKING = "thinking"
SPEAKING = "speaking"
BLOCKED = "blocked"

STATES = (IDLE, LISTENING, THINKING, SPEAKING, BLOCKED)

#: What CASPER says when it did not catch the request.
NOT_CAUGHT = "I didn't catch that. Could you repeat, or type your request?"

#: What CASPER says when the model could not be reached.
NO_MODEL = "I couldn't reach the language model right now."


class VoicePipeline:
    """Runs one voice turn at a time.

    The pieces are injected: the audio devices, the detector, the
    transcriber, the synth and the intelligence. That is what makes the
    whole turn testable with fake PCM bytes and no hardware.
    """

    def __init__(
        self,
        *,
        stt: SpeechToText,
        tts: TextToSpeech,
        output: AudioOutputDevice,
        input_device: AudioInputDevice | None = None,
        detector: WakeWordDetector | None = None,
        speak: Callable[[str], Awaitable[None]] | None = None,
        on_state: Callable[[str], None] | None = None,
    ) -> None:
        """Bind the pipeline to its pieces.

        `speak` is how a short notice reaches the owner — normally the
        synthesiser, but the terminal print is the fallback when there is
        no synth.
        """
        self._stt = stt
        self._tts = tts
        self._output = output
        self._input = input_device
        self._detector = detector
        self._speak = speak
        self._on_state = on_state
        self._state = IDLE
        self._pre_roll = PreRollBuffer(PRE_ROLL_BYTES)
        self._playback_task: asyncio.Task[None] | None = None
        self._listening = True

    @property
    def state(self) -> str:
        """The state the pipeline is in."""
        return self._state

    def _set_state(self, state: str) -> None:
        """Move to a state, and tell whoever is watching."""
        if state not in STATES:
            raise VoiceError(f"unknown voice state {state!r}")
        if state == self._state:
            return
        self._state = state
        logger.info("voice state changed", extra={"context": {"state": state}})
        if self._on_state is not None:
            try:
                self._on_state(state)
            except Exception as exc:
                # A watcher that fails must not break the voice path.
                logger.warning(
                    "the voice state watcher failed",
                    extra={"context": {"error": str(exc)}},
                )

    def set_listening(self, listening: bool) -> None:
        """Whether the pipeline should keep listening for a wake word."""
        self._listening = listening

    async def capture_request(self) -> str:
        """Listen for a wake word, then capture the request that follows.

        Returns the transcript. An empty string means there was nothing to
        transcribe.
        """
        if self._input is None or self._detector is None:
            raise VoiceError(
                "there is no microphone to listen with",
                hint="use push-to-talk, or type the request",
            )
        self._set_state(LISTENING)
        self._pre_roll.clear()
        try:
            await self._input.start_capture()
        except VoiceError:
            # The microphone is gone: the owner types instead.
            self._set_state(IDLE)
            raise
        except Exception as exc:
            # Whatever the driver raised, the meaning is the same: there is
            # no microphone. The owner types instead.
            self._set_state(IDLE)
            raise VoiceError(
                f"the microphone could not be opened: {exc}",
                hint="use push-to-talk, or type the request",
            ) from exc
        try:
            while True:
                frame = await asyncio.to_thread(self._input.read_chunk)
                self._pre_roll.append(frame)
                event = self._detector.process_frame(frame)
                if event is None:
                    continue
                self._detector.reset()
                pre_roll = self._pre_roll.take()
                return await self._capture_after_wake(pre_roll)
        finally:
            await self._input.stop_capture()

    async def _capture_after_wake(self, pre_roll: bytes) -> str:
        """Capture and transcribe the utterance that follows the wake word."""
        buffer = bytearray(pre_roll)
        silence = 0
        # How much silence ends the utterance, in frames of 80 ms.
        for _ in range(150):
            frame = await asyncio.to_thread(self._input.read_chunk)
            buffer.extend(frame)
            if _is_silent(frame):
                silence += 1
                if silence >= 10:
                    break
            else:
                silence = 0
        try:
            result = await self._stt.transcribe(bytes(buffer))
        except VoiceError as exc:
            # The speech model is not there. The owner types instead.
            logger.warning(
                "the speech could not be transcribed, so voice is text only",
                extra={"context": {"error": str(exc)}},
            )
            return ""
        except Exception as exc:
            logger.warning(
                "the transcription failed, so voice is text only",
                extra={"context": {"error": str(exc)}},
            )
            return ""
        text = result.text.strip()
        if not text:
            await self._say(NOT_CAUGHT)
            return ""
        _log_transcript(text)
        return text

    async def run_turn(
        self,
        text: str,
        *,
        request_id: str = "",
        request_factory: Callable[[str, str], Any] | None = None,
        stream_factory: Callable[[Any], AsyncIterator[str]] | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> str:
        """Ask the intelligence, speak the answer, and return the text.

        `request_factory` and `stream_factory` are how the intelligence is
        reached. They are injected so the pipeline does not depend on the
        intelligence layer directly, and so a test can drive it without one.

        The answer is spoken sentence by sentence while the model is still
        writing it, so the first sentence is on its way to the speaker
        before the last one exists.
        """
        if request_factory is None or stream_factory is None:
            raise VoiceError(
                "the voice pipeline has no intelligence to ask",
                hint="call bind(intelligence=...) before handling a request",
            )
        with correlated(request_id or "voice"):
            self._set_state(THINKING)
            request = request_factory(text, request_id)
            chunks: list[str] = []
            buffer = ""
            try:
                async for delta in stream_factory(request):
                    chunks.append(delta)
                    if on_text is not None:
                        on_text(delta)
                    buffer += delta
                    while True:
                        piece, buffer = split_complete(buffer)
                        if not piece:
                            break
                        await self._speak_piece(piece)
            except CasperError as exc:
                logger.warning(
                    "the intelligence could not answer the voice request",
                    extra={"context": {"error": str(exc)}},
                )
                await self._say(NO_MODEL)
                return NO_MODEL
            except Exception as exc:
                logger.warning(
                    "the intelligence failed on the voice request",
                    extra={"context": {"error": str(exc)}},
                )
                await self._say(NO_MODEL)
                return NO_MODEL
            answer = "".join(chunks).strip()
            if not answer:
                await self._say(NO_MODEL)
                return NO_MODEL
            tail = buffer.strip()
            if tail:
                await self._speak_piece(tail)
            # The turn is over. The pipeline is idle again, unless
            # something is still waiting on the owner.
            if self._state != BLOCKED:
                self._set_state(IDLE)
            return answer

    async def speak(self, text: str) -> None:
        """Speak a piece of text, sentence by sentence."""
        cleaned = clean_for_speech(text)
        if not cleaned:
            return
        for piece in _sentences(cleaned):
            await self._speak_piece(piece)

    async def _speak_piece(self, text: str) -> None:
        """Synthesise one piece of text and play it."""
        cleaned = clean_for_speech(text)
        if not cleaned:
            return
        # A blocked pipeline stays blocked while it says why. Moving to
        # `speaking` here would tell the HUD that nothing is waiting on
        # the owner, which is exactly the moment it matters.
        blocked = self._state == BLOCKED
        if not blocked:
            self._set_state(SPEAKING)
        try:
            async for chunk in self._tts.synthesize(cleaned):
                await self._output.play_pcm_stream(_one_chunk(chunk.pcm_bytes))
        except VoiceError as exc:
            # The audio is lost; the text is not. The caller still has it.
            logger.warning(
                "the answer could not be spoken, so it is text only",
                extra={"context": {"error": str(exc)}},
            )
        except Exception as exc:
            logger.warning(
                "the answer could not be spoken, so it is text only",
                extra={"context": {"error": str(exc)}},
            )

    async def _say(self, text: str) -> None:
        """Speak a short notice, or print it when there is no synth."""
        if self._speak is not None:
            try:
                await self._speak(text)
                return
            except Exception as exc:
                logger.warning(
                    "the notice could not be spoken",
                    extra={"context": {"error": str(exc)}},
                )
        print(text, flush=True)

    def announce_permission(self, tool: str, detail: str = "") -> None:
        """Note that something needs the owner.

        This is the only thing voice does with a permission prompt: it
        says the prompt exists. It never answers it.
        """
        self._set_state(BLOCKED)
        target = f" for {detail}" if detail else ""
        notice = f"Casper needs approval to run {tool}{target}. Check your screen."
        logger.info(
            "a permission prompt is waiting for the owner",
            extra={"context": {"tool": tool, "detail": detail}},
        )
        try:
            asyncio.get_running_loop().create_task(self._say(notice))
        except RuntimeError:
            # No event loop: there is nobody to speak to right now.
            logger.info("the approval notice could not be spoken yet")
        except Exception as exc:
            logger.info(
                "the approval notice could not be scheduled",
                extra={"context": {"error": str(exc)}},
            )

    def clear_blocked(self) -> None:
        """The prompt is answered; the voice turn carries on."""
        if self._state == BLOCKED:
            self._set_state(IDLE)

    def stop_playback(self) -> None:
        """Stop the audio that is playing now. This is the barge-in."""
        try:
            self._output.stop_playback()
        except Exception as exc:
            logger.info(
                "the playback did not stop cleanly",
                extra={"context": {"error": str(exc)}},
            )


async def _one_chunk(pcm: bytes) -> AsyncIterator[bytes]:
    """A one-chunk audio stream."""
    yield pcm


def _sentences(text: str) -> list[str]:
    """The sentences of a piece of text."""
    pieces: list[str] = []
    buffer = ""
    for char in text:
        buffer += char
        if char in ".!?" and split_complete(buffer)[0]:
            pieces.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        pieces.append(buffer.strip())
    return [piece for piece in pieces if piece]


def _is_silent(frame: bytes) -> bool:
    """Whether a frame is quiet enough to count as a pause."""
    import array

    usable = len(frame) - (len(frame) % 2)
    if usable == 0:
        return True
    samples = array.array("h")
    samples.frombytes(frame[:usable])
    return max(abs(sample) for sample in samples) < 800


def _log_transcript(text: str) -> None:
    """Log a transcript at debug level, with any secret masked."""
    logger.debug("voice transcript", extra={"context": {"text": redact(text)}})


__all__ = [
    "BLOCKED",
    "IDLE",
    "LISTENING",
    "NO_MODEL",
    "NOT_CAUGHT",
    "SPEAKING",
    "STATES",
    "THINKING",
    "VoicePipeline",
]
