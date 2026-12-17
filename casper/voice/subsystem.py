"""The voice subsystem.

This is the face of the voice subsystem: the state the HUD reads, the
lifecycle the core runs, and the one entry point the CLI calls with a
transcript.

**Nothing heavy is imported here.** The optional dependencies — faster-
whisper, kokoro-onnx, openwakeword, sounddevice — are imported inside the
adapters that use them. So `import casper.voice` works with none of them
installed, and CASPER runs exactly as it did before voice existed.

**Voice never approves.** There is no path from a transcript to a
permission decision in this module, and no hook that would let one be
added. When a prompt arises the subsystem moves to `blocked` and speaks a
notice; the gate's own timeout is the only clock.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any

from ..core.config import UserSettings
from ..core.events import EventBus
from ..core.models import Request, Source, new_id
from .audio_io import NullAudioOutput, SoundDeviceAudio
from .errors import VoiceError
from .pipeline import BLOCKED, IDLE, STATES, VoicePipeline
from .stt import FasterWhisperSTT
from .tts import KokoroOnnxTTS, NullTTS
from .wake import AlwaysAwakeDetector, OpenWakeWordDetector

logger = logging.getLogger("casper.voice.subsystem")

#: Where the Kokoro model files live, unless the environment says otherwise.
MODEL_DIR_ENV = "CASPER_VOICE_MODEL_DIR"
DEFAULT_MODEL_DIR = "models/voice"

#: The files the Kokoro ONNX route needs.
KOKORO_MODEL_FILE = "kokoro-v1.0.onnx"
KOKORO_VOICES_FILE = "voices-v1.0.bin"


class VoiceSubsystem:
    """CASPER's voice interface.

    Registered with the core like any other subsystem. The core never
    imports this module; the CLI does, when the owner asked for voice.
    """

    name = "voice"

    def __init__(self, *, settings: UserSettings, bus: EventBus) -> None:
        """Bind the subsystem to the owner's settings and the event bus.

        Nothing is loaded here. The optional dependencies are needed only
        when the voice is actually used.
        """
        self._settings = settings
        self._bus = bus
        self._state = IDLE
        self._available = False
        self._intelligence: Any = None
        self._conversation_id = ""
        self._pipeline: VoicePipeline | None = None
        self._audio: SoundDeviceAudio | None = None
        self._push_to_talk = False
        self._watcher: asyncio.Task[None] | None = None

    # -- the public surface -------------------------------------------------

    @property
    def state(self) -> str:
        """What the voice subsystem is doing."""
        return self._state

    @property
    def available(self) -> bool:
        """Whether voice can actually run.

        False until the microphone and the models are known to be there.
        The HUD reads this to show whether the voice button works.
        """
        return self._available

    def bind(
        self,
        *,
        intelligence: Any = None,
        conversation_id: str = "",
    ) -> None:
        """Give the subsystem the intelligence it asks.

        Called once the CLI has built CentralIntelligence. The reference is
        filled in later rather than in the constructor because the CLI
        builds the voice before it builds the intelligence.
        """
        self._intelligence = intelligence
        self._conversation_id = conversation_id

    def watch_bus(self) -> None:
        """Listen to the bus for the permission events.

        When a prompt goes out, the voice says so and moves to `blocked`.
        **This is observation, not a decision.** The voice never answers a
        prompt, and the gate's own timeout is the only clock.
        """
        if self._watcher is not None:
            return
        self._watcher = asyncio.create_task(self._watch_permissions())

    async def _watch_permissions(self) -> None:
        """Watch the bus for a prompt that needs the owner."""
        queue = self._bus.subscribe()
        try:
            while True:
                event = await queue.get()
                if event.type == "permission.pending":
                    self.announce_permission(
                        str(event.data.get("tool", "a tool")),
                        str(event.data.get("detail", "")),
                    )
                elif event.type == "permission.decision":
                    self.clear_blocked()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "the voice stopped watching the permission events",
                extra={"context": {"error": str(exc)}},
            )

    async def start(self) -> None:
        """Start the voice subsystem."""
        if not self._settings.voice_enabled:
            logger.info("voice is disabled in the settings, so it is not started")
            self._set_state(IDLE)
            return
        self._push_to_talk = self._settings.push_to_talk
        try:
            self._build()
        except VoiceError as exc:
            # A missing dependency or a missing sound card is a degradation,
            # not a reason to stop CASPER from starting.
            logger.warning(
                "voice could not start, so it is text only",
                extra={"context": {"error": str(exc)}},
            )
            self._available = False
            self._set_state(IDLE)
            return
        self._available = True
        self._set_state(IDLE)
        self.watch_bus()
        logger.info(
            "voice started",
            extra={
                "context": {
                    "push_to_talk": self._push_to_talk,
                    "barge_in": self._settings.barge_in_enabled,
                }
            },
        )

    async def stop(self) -> None:
        """Stop the voice subsystem."""
        watcher = self._watcher
        self._watcher = None
        if watcher is not None:
            watcher.cancel()
            try:
                await watcher
            except (asyncio.CancelledError, Exception):
                pass
        pipeline = self._pipeline
        self._pipeline = None
        self._audio = None
        self._available = False
        if pipeline is not None:
            pipeline.stop_playback()
        self._set_state(IDLE)

    async def handle_request(self, text: str, *, request_id: str = "") -> str:
        """Answer a spoken request, and speak the answer.

        This is the integration point the CLI calls. The text has already
        been transcribed; the subsystem asks Central Intelligence, speaks
        what comes back, and returns the answer as text so the transcript
        and the terminal both have it.
        """
        spoken = text.strip()
        if not spoken:
            return ""
        if self._intelligence is None:
            raise VoiceError(
                "the voice subsystem has no intelligence to ask",
                hint="call bind(intelligence=...) before handling a request",
            )
        pipeline = self._pipeline or self._build_pipeline()
        request_id = request_id or new_id()

        def request_factory(body: str, rid: str) -> Request:
            return Request(
                text=body,
                request_id=rid,
                source=Source.VOICE,
                conversation_id=self._conversation_id or None,
            )

        def stream_factory(request: Request):
            return self._intelligence.stream(request)

        return await pipeline.run_turn(
            spoken,
            request_id=request_id,
            request_factory=request_factory,
            stream_factory=stream_factory,
        )

    async def set_listening_mode(self, enabled: bool) -> None:
        """Whether the subsystem keeps listening for a wake word."""
        self._push_to_talk = not enabled
        if self._pipeline is not None:
            self._pipeline.set_listening(enabled)

    def trigger_push_to_talk(self) -> None:
        """The owner has said they are ready to talk.

        This is the push-to-talk path. It is a signal to the capture loop,
        not a request in itself: the audio that follows is what is
        transcribed.
        """
        self._push_to_talk = True
        logger.info("push to talk was triggered")

    # -- the internals ------------------------------------------------------

    def _build(self) -> None:
        """Build the pipeline, or say why it cannot be built."""
        audio = SoundDeviceAudio()
        if not audio.has_microphone():
            raise VoiceError(
                "no microphone was found",
                hint="connect a microphone, or type your requests",
            )
        self._audio = audio
        self._pipeline = self._build_pipeline()

    def _build_pipeline(self) -> VoicePipeline:
        """Build the pipeline from the current settings."""
        settings = self._settings
        tts = self._build_tts()
        output = NullAudioOutput() if tts is None else self._audio_output()
        detector = (
            AlwaysAwakeDetector()
            if settings.push_to_talk
            else OpenWakeWordDetector(threshold=settings.wake_sensitivity)
        )
        return VoicePipeline(
            stt=FasterWhisperSTT(),
            tts=tts or NullTTS(),
            output=output,
            input_device=self._audio,
            detector=detector,
            speak=self._speak,
            on_state=self._set_state,
        )

    def _build_tts(self) -> KokoroOnnxTTS | None:
        """The synth, when the model files are there.

        There is no synth without the model files: the answer is still
        produced and still returned as text, so nothing is lost.
        """
        directory = Path(os.environ.get(MODEL_DIR_ENV, DEFAULT_MODEL_DIR))
        model = directory / KOKORO_MODEL_FILE
        voices = directory / KOKORO_VOICES_FILE
        if not (model.is_file() and voices.is_file()):
            logger.info(
                "the speech model files were not found, so voice is text only",
                extra={
                    "context": {
                        "directory": str(directory),
                        "hint": f"place {KOKORO_MODEL_FILE} and {KOKORO_VOICES_FILE} there",
                    }
                },
            )
            return None
        return KokoroOnnxTTS(
            model_path=str(model),
            voices_path=str(voices),
            voice=self._settings.voice,
            speed=self._settings.voice_speed,
        )

    def _audio_output(self) -> Any:
        """The speaker, or a silent one when there is no sound card."""
        if self._audio is None:
            return NullAudioOutput()
        return self._audio

    async def _speak(self, text: str) -> None:
        """Speak a short notice through the synth, or print it."""
        pipeline = self._pipeline
        if pipeline is None:
            print(text, flush=True)
            return
        await pipeline.speak(text)

    def _set_state(self, state: str) -> None:
        """Move to a state, and tell the surfaces."""
        if state not in STATES:
            raise VoiceError(f"unknown voice state {state!r}")
        if state == self._state:
            return
        self._state = state
        logger.info("voice state changed", extra={"context": {"state": state}})
        try:
            self._bus.emit("voice.state", {"state": state})
        except Exception as exc:
            # The bus is a projection. It must never break the voice path.
            logger.warning(
                "the voice state could not be published",
                extra={"context": {"error": str(exc)}},
            )

    def announce_permission(self, tool: str, detail: str = "") -> None:
        """Note that something needs the owner.

        This is the only thing voice does with a permission prompt: it says
        the prompt exists. It never answers it.
        """
        self._set_state(BLOCKED)
        if self._pipeline is not None:
            self._pipeline.announce_permission(tool, detail)

    def clear_blocked(self) -> None:
        """The prompt is answered; the voice turn carries on."""
        if self._pipeline is not None:
            self._pipeline.clear_blocked()
        if self._state == BLOCKED:
            self._set_state(IDLE)


__all__ = ["VoiceSubsystem"]
