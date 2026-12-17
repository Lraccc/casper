# CASPER — Voice Architecture Plan

> Implementation-ready architecture blueprint for Phase 5 (Voice Interaction).
>
> Companion to `CASPER.md` (§7 Voice Identity), `ARCHITECTURE.md` (§2.2, §3.10–3.12, §4.1, §6, §7, §8, §10.4–10.6, §12 questions 6–8), `ROADMAP.md` (Phase 5, tasks 5.1–5.11, task 0.6, task 7.2), and `CLAUDE.md`.

---

## 1. Scope & Non-Goals

### 1.1 Purpose & Scope
The Voice subsystem adds continuous, hands-free spoken interaction to CASPER. It is an **Interaction Layer** surface that converts continuous microphone audio into normalized text requests for the core, and converts Central Intelligence response streams into spoken audio matching CASPER's voice identity ("deep male, warm baritone, natural, clear, unhurried, slightly futuristic").

### 1.2 Non-Goals
* **Not a replacement for the Core Application or CLI.** Voice is an *optional interface* (ARCHITECTURE.md §2.2). The core must never depend on or import any module inside `casper/voice/`. CASPER runs identically when voice dependencies or hardware are absent.
* **Not a permission gate bypass.** Voice does NOT approve sensitive or critical side-effects, nor does it weaken gate rules. Spoken approvals are non-binding. Gate prompts remain anchored to the HUD overlay or terminal interface.
* **Not a cloud-dependent audio stack.** Speech-to-text (STT), wake-word detection, and text-to-speech (TTS) are local-first and function completely offline. Cloud options remain optional fallbacks.
* **Not an autonomous speech synthesizer.** CASPER speaks when addressed (or to report explicitly requested background task outcomes); it never talks unsolicited or over the user.

---

## 2. Layer Placement & System Dependencies

Per `ARCHITECTURE.md` §2, CASPER uses a 4-layer architecture:

1. **Interaction Layer**: Voice Subsystems (`casper/voice/`), Desktop Interface / HUD, CLI (`casper/cli.py`).
2. **Intelligence Layer**: Central Intelligence (`casper/intelligence/central.py`), Model Router, Conversation Engine, Agent Orchestrator.
3. **Core Layer**: Lifecycle (`casper/core/lifecycle.py`), Configuration (`casper/core/config.py`), Logging (`casper/core/logging.py`), Credentials, Memory, Permissions.
4. **Platform Layer**: OS, Filesystem, Audio Devices (PyAudio/sounddevice), Process execution.

### Dependency Direction & Import Boundaries
```
Interaction Layer [casper/voice/]
        │
        ▼ (Calls only Central Intelligence, Logging, Config, Subsystem Protocol)
Intelligence Layer [casper/intelligence/central.py]
        │
        ▼
Core Layer [casper/core/]
```

* `casper/voice/` imports from `casper.core.*` (models, logging, errors, config, lifecycle) and `casper.intelligence.central` (`CentralIntelligence`, `ExecutionInfo`).
* `casper/voice/` **NEVER** imports from model providers (`casper.providers`), memory stores directly, tool executors, or vendor SDKs.
* `casper/core/`, `casper/intelligence/`, `casper/orchestration/`, `casper/tools/`, `casper/providers/` **NEVER** import from `casper/voice/`.

---

## 3. Package Structure & Module Specifications

All code lives in `casper/voice/`.

```
casper/voice/
├── __init__.py          # Exports VoiceSubsystem and public domain models
├── stt.py               # Speech-to-Text protocol, adapters (FasterWhisperSTT), VAD
├── tts.py               # Text-to-Speech protocol, adapters (KokoroTTS), audio rendering
├── wake.py              # Wake-word detection protocol, adapters (OpenWakeWordDetector)
├── pipeline.py          # VoiceTurn Pipeline (Wake -> STT -> CI -> TTS lifecycle)
├── audio_io.py          # PyAudio/sounddevice non-blocking capture & playback streams
├── text_cleaner.py      # Spoken rendering rules (markdown stripping, abbreviation expansion)
└── subsystem.py        # VoiceSubsystem implementing core.lifecycle.Subsystem
```

### 3.1 `casper/voice/audio_io.py`
* **Responsibility**: Manages low-level audio hardware capture (microphone) and playback (speakers) asynchronously using standard sound device bindings.
* **Public Interface**:
  ```python
  class AudioInputDevice(Protocol):
      async def start_capture(self) -> None: ...
      async def stop_capture(self) -> None: ...
      def read_chunk(self, block_size: int = 1280) -> bytes: ... # PCM 16kHz 16-bit mono
      @property
      def is_active(self) -> bool: ...

  class AudioOutputDevice(Protocol):
      async def play_pcm_stream(self, chunk_stream: AsyncIterator[bytes], sample_rate: int = 24000) -> None: ...
      def stop_playback(self) -> None: ...
      @property
      def is_playing(self) -> bool: ...
  ```
* **Concrete Adapter**: `PyAudioDevice` wrapping `pyaudio` (or `sounddevice`), operating on `16000 Hz, 16-bit PCM mono` for input, and up to `24000 Hz 16-bit mono` for output.

### 3.2 `casper/voice/wake.py`
* **Responsibility**: Runs continuous, low-CPU wake-word detection against incoming raw PCM audio streams.
* **Public Interface**:
  ```python
  @dataclass(frozen=True, slots=True)
  class WakeEvent:
      phrase: str              # Matched phrase ("hey casper", "casper")
      confidence: float        # Detection score 0.0 - 1.0
      pre_roll_pcm: bytes      # Audio buffer preceding activation (e.g. 500ms)
      timestamp: float

  class WakeWordDetector(Protocol):
      def process_frame(self, pcm_data: bytes) -> WakeEvent | None: ...
      def reset(self) -> None: ...
  ```
* **Concrete Adapter**: `OpenWakeWordDetector` wrapping `openwakeword.Model` using ONNX Runtime.

### 3.3 `casper/voice/stt.py`
* **Responsibility**: Transcribes captured audio buffers or streams into clean text.
* **Public Interface**:
  ```python
  @dataclass(frozen=True, slots=True)
  class TranscriptionResult:
      text: str
      language: str
      confidence: float
      duration_seconds: float

  class SpeechToText(Protocol):
      async def transcribe(self, pcm_data: bytes, sample_rate: int = 16000) -> TranscriptionResult: ...
      async def transcribe_stream(self, pcm_stream: AsyncIterator[bytes]) -> AsyncIterator[str]: ...
  ```
* **Concrete Adapter**: `FasterWhisperSTT` wrapping `faster_whisper.WhisperModel`.

### 3.4 `casper/voice/text_cleaner.py`
* **Responsibility**: Applies spoken rendering rules (ARCHITECTURE.md §3.12) to text before sending to TTS.
* **Public Interface**:
  ```python
  def clean_for_speech(text: str) -> str: ...
  def chunk_sentences(text_stream: AsyncIterator[str]) -> AsyncIterator[str]: ...
  ```
* **Rules**: Strips markdown formatting (`**`, `#`, `*`, `` ` ``, ```` ``` ````), converts code blocks to "code block omitted", expands abbreviations (e.g., `API` -> `A P I` or `api`, `e.g.` -> `for example`, `i.e.` -> `that is`, `HTTP` -> `H T T P`), formats URLs (e.g. `https://api.tavily.com` -> `tavily search API`), strips markdown tables/lists into natural flowing sentences, and normalizes numbers/symbols (`$` -> `dollars`, `%` -> `percent`).

### 3.5 `casper/voice/tts.py`
* **Responsibility**: Synthesizes spoken audio from text streams.
* **Public Interface**:
  ```python
  @dataclass(frozen=True, slots=True)
  class AudioChunk:
      pcm_bytes: bytes
      sample_rate: int = 24000
      is_final: bool = False

  class TextToSpeech(Protocol):
      async def synthesize(self, text: str, voice: str | None = None, speed: float = 1.0) -> AsyncIterator[AudioChunk]: ...
  ```
* **Concrete Adapter**: `KokoroTTS` wrapping `kokoro_onnx.Kokoro` (the ONNX runtime — see the decision in §5.2).

### 3.6 `casper/voice/pipeline.py` & `subsystem.py`
* **Responsibility**: Coordinates the voice lifecycle: `WakeWord -> Audio Capture -> STT -> Central Intelligence -> Spoken Rendering -> TTS -> Audio Playback`. Handles barge-in interruptions and error fallback paths.
* **Public Interface**:
  ```python
  class VoiceSubsystem(Subsystem):
      name = "voice"
      def __init__(self, ci: CentralIntelligence, config: SystemConfig, user_settings: UserSettings) -> None: ...
      async def start(self) -> None: ...
      async def stop(self) -> None: ...
      async def set_listening_mode(self, enabled: bool) -> None: ...
      def trigger_push_to_talk(self) -> None: ...
  ```

---

## 4. Replaceable Provider Interfaces

To satisfy `ARCHITECTURE.md` §3.6 and D24/D25 patterns, all voice integrations follow the `Protocol` + concrete adapter + registry pattern.

```python
# Provider Registries
STT_PROVIDERS = STTProviderRegistry()     # e.g., "faster-whisper", "whisper-api", "stub"
TTS_PROVIDERS = TTSProviderRegistry()     # e.g., "kokoro", "piper", "stub"
WAKE_PROVIDERS = WakeProviderRegistry()   # e.g., "openwakeword", "porcupine", "stub"
```

A new STT/TTS/wake-word engine requires adding **one new class implementing the respective Protocol and one registry line**, with zero changes to `pipeline.py` or the core application.

---

## 5. Concrete Voice Provider Audition & Evaluation

### 5.1 Speech-to-Text (STT) Evaluation

| Attribute | `faster-whisper` (Recommended) | `openai-whisper` (Alternative) | Cloud STT (e.g. OpenAI/Groq) |
|---|---|---|---|
| **Engine / Backend** | CTranslate2 (C++ inference engine for Transformer models) | Native PyTorch | Remote REST / WebSocket API |
| **Licence** | MIT (`faster-whisper` & `ctranslate2`) | MIT | Proprietary API |
| **Model Size / VRAM** | `small.en` (~480MB, 1GB RAM int8 CPU) / `distil-small.en` | `small.en` (~480MB, 2GB+ PyTorch RAM) | N/A (0 local) |
| **Execution** | CPU (`int8` / `float32`) & CUDA (`float16` / `int8_float16`) | PyTorch CPU / CUDA | Network outbound |
| **Latency (CPU)** | ~0.3s–0.8s for 5s audio chunk | ~1.5s–3.0s for 5s audio chunk | ~0.5s + Network round-trip |
| **Dependencies** | `faster-whisper>=1.0`, `av>=11`, `ctranslate2>=4.0` | `openai-whisper`, `torch`, `tiktoken` | `httpx` / `openai` SDK |
| **Windows Packaging** | Pre-built `win_amd64` wheels for `ctranslate2` & `av` (no system `ffmpeg` required) | Requires PyTorch setup and `ffmpeg.exe` on PATH | Simple HTTP |
| **Offline Posture** | **100% Local / Offline** | **100% Local / Offline** | Audio leaves machine |

**STT Recommendation**: **`faster-whisper`** using the `small.en` (or `base.en`) model running on CPU (`compute_type="int8"`).
* *Reason*: 4x faster execution than native PyTorch Whisper on CPU, standard MIT licence, self-contained wheels via PyAV (no system FFmpeg installation needed on Windows), built-in Silero VAD filtering (`vad_filter=True`), and zero network dependency.

### 5.2 Text-to-Speech (TTS) Evaluation

| Attribute | `Kokoro-82M` (Recommended) | `Piper TTS` (Alternative 1) | Cloud TTS (e.g. ElevenLabs) |
|---|---|---|---|
| **Architecture** | 82M parameter StyleTTS2/Lightweight Neural TTS | VITS / ONNX-based neural TTS | Remote Cloud API |
| **Licence** | Code: Apache-2.0 / Weights: Apache-2.0 (`hexgrad/Kokoro-82M`) | Code: MIT/GPL / Weights: Mixed | Proprietary API |
| **Voice Quality** | **Natural, warm baritone bar** (`am_michael`, `am_adam`, `bm_george`). Matches §7 Identity natively. | Good, but slightly robotic in lower-res voices | Highest, custom voice clones |
| **Model Size / Memory** | ~82M parameters (~320MB model file + 500KB voice pack `.pt`) | ~15MB–60MB per voice model | 0 local |
| **Execution** | Local CPU via `onnxruntime` | Local CPU via `onnxruntime` | Network outbound |
| **Pacing & Speed** | Natural cadence, configurable speed multiplier (`speed=1.0`) | Fast, adjustable | Natural |
| **Dependencies** | `kokoro-onnx>=0.6.1`, `soundfile`, `phonemizer`, `espeakng-loader`, `onnxruntime` | `piper-tts`, `onnxruntime` | `httpx` / SDK |
| **Windows Packaging** | Standard `win_amd64` PyPI wheels | Binary / PyPI wheels | HTTP |
| **Offline Posture** | **100% Local / Offline** | **100% Local / Offline** | Text leaves machine |

**TTS Recommendation**: **`Kokoro-82M`** using voice pack `am_michael` or `am_adam`, on the **ONNX runtime**.
* *Reason*: Delivers the required "deep male, warm baritone, natural, unhurried, slightly futuristic" voice identity natively without synthetic robotic artifacts. Licensed under Apache-2.0 (both code and weights), lightweight 82M footprint runs in real-time on CPU, and supports sentence-by-sentence streaming.

**Decision — the Kokoro runtime is ONNX, not PyTorch.** The `kokoro` package on PyPI (0.9.4) declares `torch`, `transformers` and `huggingface-hub` as hard install dependencies, so installing it pulls in the full PyTorch stack — roughly a gigabyte of wheels for a voice CASPER speaks a few sentences with. The `kokoro-onnx` package (0.6.1) provides the same Kokoro-82M weights through `onnxruntime` instead: **no `torch`**, no `transformers`, no `huggingface-hub`. The model files (`kokoro-v1.0.onnx`, `voices-v1.0.bin`) are downloaded once, ahead of time, into the local voice model directory — they are not fetched at inference time. Licensing is unchanged and acceptable: the `kokoro-onnx` code is MIT and the Kokoro weights are Apache-2.0. Both the plan's §15 dependency list and §16.1's risk table were corrected to match this decision; the earlier draft of §16.1 that said "Kokoro requires PyTorch runtime" was the contradiction, and it is now resolved rather than deferred.

*Shortcut*: the ONNX export of Kokoro is a third-party community package rather than the reference implementation, and it phonemises through espeak rather than the reference package's `misaki` pipeline. If the reference `kokoro` package ever ships a first-class ONNX path, or if espeak's phonemisation quality is judged worse than `misaki`'s on the voice identity, migrate to it — the `TextToSpeech` protocol (§4) is the seam, so only the adapter changes.*

### 5.3 Wake-Word Detection Evaluation

| Attribute | `openWakeWord` (Recommended) | `Picovoice Porcupine` (Alternative) | Vosk Keyword Spotting |
|---|---|---|---|
| **Engine** | ONNX Runtime / TFLite over audio features | Proprietary Picovoice C engine | Kaldi / Vosk ASR engine |
| **Licence** | Code: Apache-2.0 / Models: CC BY-NC-SA 4.0 | Proprietary (Free tier requires AccessKey & cloud check-in) | Apache-2.0 |
| **Memory / CPU** | ~15MB RAM, <2% single CPU core | <1MB RAM, <1% CPU | >100MB RAM, 5-10% CPU |
| **Custom Wake Words** | Custom training pipeline (ONNX format); pretrained models available | Custom via Picovoice Console (requires account) | Custom via acoustic grammar |
| **Windows Support** | Excellent (`onnxruntime` on Windows) | Excellent (`pvporcupine` PyPI wheel) | Good |
| **Privacy / Offline** | **100% Local / Offline** (No phone home) | Requires internet access for AccessKey validation | **100% Local / Offline** |

**Wake-Word Recommendation**: **`openWakeWord`**.
* *Reason*: 100% local and open-source (Apache-2.0 code), zero telemetry or commercial API key requirements, runs efficiently on Windows via `onnxruntime`, and supports training custom "Hey Casper" ONNX models via synthetic speech generation.

---

## 6. Voice Turn Lifecycle & Error Sequences

### 6.1 Standard Voice Turn Sequence

```
User          WakeEngine       AudioCapture       STT           CentralIntel        TTS        AudioPlayback
 │                 │                 │             │                 │               │               │
 ├──"Hey Casper"──►│                 │             │                 │               │               │
 │                 ├──WakeEvent─────►│             │                 │               │               │
 │                 │  (Start Capture)│             │                 │               │               │
 ├──"What's..."───►│                 ├──PCM Buffer─►│                 │               │               │
 │                 │                 │ (Speech End)├──Transcript─────►│               │               │
 │                 │                 │             │ ("What's...")   ├──stream()────►│               │
 │                 │                 │             │                 │ (Text stream) ├──AudioChunks─►│
 │                 │                 │             │                 │               │ (Sentence 1)  ├──Spoken PCM─►
 │                 │                 │             │                 │               │               │ (Sentence 2)─►
 │                 │                 │             │                 │               │ (Completed)   │ (Completed)
 │                 ├──Reset Standby─►│             │                 │               │               │
```

### 6.2 Barge-In / Interruption Sequence
1. While `AudioPlayback` is outputting TTS PCM chunks, `AudioCapture` remains active in a low-gain background mode.
2. `WakeEngine` or VAD detects incoming speech from the user ("Casper, stop" or any new wake phrase).
3. `VoiceTurnPipeline` immediately invokes `AudioOutputDevice.stop_playback()` and cancels the active TTS synthesis task.
4. Active speech output ceases immediately (<100ms latency).
5. The pipeline clears TTS audio queues and transitions directly into new audio capture for the interrupting command.

### 6.3 Failure & Degradation Sequences

| Failure Mode | Detection | System Action | Spoken / User Output |
|---|---|---|---|
| **Microphone Unavailable / Disconnected** | `AudioInputDevice.start_capture()` raises `OSError` / `PyAudioError` | Subsystem marks input state `DEGRADED`. Switches to Push-to-Talk / HUD / CLI mode. Logged with correlation ID. | Text output delivered to CLI/HUD: *"Microphone unavailable. Spoken input disabled; type your request."* |
| **Wake Word False Activation (No Speech)** | Audio buffer after wake word contains only silence / noise (`VAD` confidence < 0.2) | Pipeline cancels STT pass, logs event, and immediately returns to wake-word standby. | Silence. No audio played, no model call made. |
| **STT Failure / Low Confidence** | `FasterWhisperSTT` returns empty transcript or average logprob < threshold | Pipeline aborts Central Intelligence routing. | Speaks: *"I didn't catch that. Could you repeat or type your request?"* |
| **Central Intelligence / Provider Error** | `CentralIntelligence.stream()` raises `ProviderError` / `TimeoutError` | Error caught by `VoiceTurnPipeline`. CI returns exception hint. | Speaks: *"I couldn't reach the language model right now. [Hint text]"* |
| **TTS Synthesis Failure** | `KokoroTTS.synthesize()` raises exception or missing audio driver | TTS pipeline fails safely. Voice subsystem falls back to text-only output. | Response text is printed to HUD/CLI terminal in full. Response is NOT lost. |

---

## 7. Integration Contract with Core

### 7.1 Input Entry Point: `CentralIntelligence.stream()`
Voice enters Central Intelligence using the existing domain models (`casper/core/models.py`):

```python
# Construct Normalized Voice Request
request = Request(
    text=transcript.text,
    source=Source.VOICE,          # Enum member Source.VOICE
    conversation_id=active_id     # From ConversationManager
)

# Stream Answer
async for text_delta in central_intelligence.stream(request):
    # Pass text_delta to TextCleaner -> SentenceChunker -> KokoroTTS
    pass

# Retrieve Metadata Post-Stream
exec_info: ExecutionInfo = central_intelligence.last_info
```

### 7.2 Handling `Source.VOICE`
* In `CentralIntelligence` and `ConversationEngine`, `Source.VOICE` is passed through in `Request`.
* **No branching or special logic is injected into the Core or Intelligence layers for `Source.VOICE`**. The intelligence layer processes `Source.VOICE` identically to `Source.TEXT`.
* `Source.VOICE` is recorded in `conversations.db` (`ConversationRecord.source = "voice"`) so that voice turns are identified in conversation histories and logs.

---

## 8. Configuration & Settings Mapping

Following `ARCHITECTURE.md` §8:
* **System Config (`config.toml`)**: Read at startup, immutable at runtime.
* **User Settings (`settings.json`)**: Editable by owner/UI, hot-reloadable.

### 8.1 User Settings (`casper/core/config.py` - `UserSettings`)
The following fields already exist in `UserSettings` but are currently unused; Voice activates them:
* `voice`: `str = "am_michael"` (maps to Kokoro voice pack name)
* `voice_speed`: `float = 1.0` (0.5 to 2.0 range)
* `wake_sensitivity`: `float = 0.7` (0.0 to 1.0 threshold for wake word)

**New Proposed User Settings Keys**:
* `voice_enabled`: `bool = True` (Master toggle for voice subsystem)
* `push_to_talk`: `bool = False` (If True, disables continuous wake-word listening in favor of manual hotkey/trigger)
* `barge_in_enabled`: `bool = True` (Allows user speech to interrupt TTS playback)

### 8.2 System Config (`casper/core/config.py` - `SystemConfig`)
**New Proposed System Config Keys**:
```toml
# Voice Subsystem Configurations
voice_stt_provider = "faster-whisper"
voice_stt_model = "small.en"
voice_stt_device = "cpu"            # "cpu", "cuda", "auto"
voice_stt_compute_type = "int8"     # "int8", "float16", "float32"

voice_tts_provider = "kokoro"
voice_tts_model = "hexgrad/Kokoro-82M"
voice_tts_device = "cpu"

voice_wake_provider = "openwakeword"
voice_wake_model = "hey_casper"     # or "hey_jarvis" / custom ONNX path
voice_audio_input_device = ""       # Empty = OS default input
voice_audio_output_device = ""      # Empty = OS default output
```

---

## 9. Integration with Permission Gate

### 9.1 Principle: Non-Bypass & Terminal/HUD Degradation
Voice **NEVER** bypasses or auto-approves `SENSITIVE` or `CRITICAL` permission requests.

1. When an agent running under a voice request proposes a tool call requiring permission (e.g. `web_search`, `write_file`), `PermissionGate.check()` is invoked.
2. Voice does **NOT** accept a spoken "yes" or "yeah" as valid authorization (spoken consent is unauthenticated and prone to false positives).
3. Authorization path:
   * **HUD Attached**: The permission prompt renders on the HUD overlay with explicit Approve/Deny buttons.
   * **HUD Absent / Terminal Mode**: The prompt renders in the terminal (`_ConsoleApprovalPrompt`).
4. **Spoken Announcement**: When a prompt is triggered during a voice turn, CASPER speaks a brief notice:
   > *"Casper requires approval to execute web search for Tavily API. Please check your screen."*
5. If the prompt times out (default 60s), `PermissionGate` records `Decision.TIMED_OUT` (a denial). The model receives the denial as a recoverable tool result.

---

## 10. Observability & Logging Security

### 10.1 Correlation Tracing
Using `casper/core/logging.py`:
Every voice turn generates a single `request_id` (UUID4). The correlation context contextvar `correlation_id` binds the entire lifecycle:
```json
{"timestamp": "2026-12-15T10:15:30Z", "level": "info", "logger": "casper.voice.wake", "correlation_id": "req_9f8a2b", "message": "wake word detected", "context": {"phrase": "hey casper", "confidence": 0.88}}
{"timestamp": "2026-12-15T10:15:31Z", "level": "info", "logger": "casper.voice.stt", "correlation_id": "req_9f8a2b", "message": "stt complete", "context": {"duration": 2.1, "language": "en"}}
{"timestamp": "2026-12-15T10:15:32Z", "level": "info", "logger": "casper.intelligence.central", "correlation_id": "req_9f8a2b", "message": "request routed", "context": {"model": "provider/model"}}
```

### 10.2 Logging Privacy Rules
* **Raw Audio PCM Data**: **NEVER** written to log files or disk storage. Audio lives only in transient in-memory buffers.
* **Transcripts**: Spoken transcripts are logged under `debug` level only. Transcripts are redacted using `redact()` before logging to ensure accidental spoken credentials or private numbers are masked.
* **Transcript Storage**: Spoken transcripts land in `conversations.db` as standard messages (D19, D23). Plaintext at rest limitations apply identically as documented in D23.

---

## 11. Security & Privacy Boundaries

1. **Microphone as Capture Surface**: Audio input is Boundary 1 Untrusted Input (`ARCHITECTURE.md` §6). Spoken words are converted to text and fenced via `casper/core/untrusted.py` if returned via voice tools.
2. **Local Processing Guarantee**: STT (faster-whisper), TTS (Kokoro), and Wake-Word (openWakeWord) execute entirely on-device in local Python/C++ runtimes. No audio data or transcripts leave the host machine for voice processing.
3. **No Hidden Listening**: The voice subsystem exposes active capture state (`is_listening`) for UI/HUD indicators (Phase 7 / task 7.2).

---

## 12. Roadmap & Phase Mapping

This plan implements **Phase 5 (Voice)** tasks 5.1–5.11, and connects to Phase 0 (0.6) and Phase 7 (7.2).

### Delivery Sequence & Task Mapping

```
Milestone V1: Core Audio I/O & Text Cleaners (Tasks 5.5, 5.10 slice)
      │
      ▼
Milestone V2: Offline STT & TTS Adapters (Tasks 5.4, 5.5, 5.6)
      │
      ▼
Milestone V3: Wake-Word Detection & Buffer Handoff (Tasks 5.1, 5.2, 5.3)
      │
      ▼
Milestone V4: Full Voice Conversation Lifecycle & Interruption (Tasks 5.7, 5.8, 5.9)
      │
      ▼
Milestone V5: Tuning, Diagnostics & Push-to-Talk Fallback (Tasks 5.10, 5.11)
```

### ROADMAP Phase 5 Definition of Done Verification Matrix

| Phase 5 Definition of Done Item | Architecture Plan Satisfaction Strategy |
|---|---|
| *"Hey Casper" activates CASPER reliably in real environment* | Implemented via `openWakeWord` detector with tuned ONNX thresholds (`wake_sensitivity = 0.7`) and pre-roll PCM buffers. |
| *Utterance following wake phrase captured in full (no clipping)* | Implemented via 500ms sliding PCM ring buffer in `AudioInputDevice` passed directly to `SpeechToText`. |
| *Spoken request produces spoken response without manual step* | Driven end-to-end by `VoiceTurnPipeline` event loop. |
| *Partial transcripts appear while speaking* | `SpeechToText.transcribe_stream()` yields partial tokens for HUD display. |
| *User can interrupt playback immediately* | Barge-in listener monitors audio input during TTS playback; invokes `stop_playback()` on detected speech. |
| *Voice matches identity direction (deep male, warm)* | Kokoro-82M synthesizer configured with `am_michael` / `am_adam` natural baritone voice models. |
| *Spoken output contains no markdown, tables, or lists* | Pre-synthesis formatting via `text_cleaner.clean_for_speech()`. |
| *Mic unavailable / STT failure degrades to text path* | Handled via safe error boundaries in `VoiceSubsystem`; fallback outputs text to HUD/CLI. |
| *Idle listening CPU and memory measured/acceptable* | `openWakeWord` ONNX CPU usage <2%, memory <20MB during standby. |
| *Tests cover handoff, text cleaner, and interruption* | Full offline unit and contract test suite in `tests/test_voice_*.py`. |

---

## 13. Implementation Milestones

### Milestone V1: Spoken Text Formatting & Audio Infrastructure
* **Ships**: `casper/voice/text_cleaner.py`, `casper/voice/audio_io.py`, `tests/test_voice_cleaner.py`.
* **Proves**: Markdown stripping, sentence chunking, abbreviation expansion, and sound device abstractions. Fully testable without physical audio hardware via mock PCM streams.

### Milestone V2: STT and TTS Adapters
* **Ships**: `casper/voice/stt.py` (`FasterWhisperSTT`), `casper/voice/tts.py` (`KokoroTTS`), `tests/test_voice_adapters.py`.
* **Proves**: Protocol compliance, offline transcription from PCM buffers, and TTS audio synthesis chunking.

### Milestone V3: Wake-Word & Handoff Pipeline
* **Ships**: `casper/voice/wake.py` (`OpenWakeWordDetector`), `tests/test_voice_wake.py`.
* **Proves**: Pre-roll PCM buffer preservation, wake-word activation triggering, and low-CPU idle state.

### Milestone V4: End-to-End Voice Subsystem & Interruption
* **Ships**: `casper/voice/pipeline.py`, `casper/voice/subsystem.py`, `tests/test_voice_pipeline.py`.
* **Proves**: Complete wake -> STT -> CI -> TTS turn execution, barge-in interruption handling, and `Subsystem` lifecycle integration.

---

## 14. Offline Testing Strategy

Per CASPER house rules: **No test may hit the network. No physical microphone required.**

1. **Mock Audio Hardware**: Tests supply pre-recorded `16kHz 16-bit PCM` WAV fixtures representing silence, wake phrases, commands, and noise.
2. **STT Testing**: `FasterWhisperSTT` is tested using local synthetic audio fixtures or stubbed CTranslate2 models (`httpx2.MockTransport` / mock adapters).
3. **TTS Testing**: `KokoroTTS` is verified using offline voice tensors (`.pt` files) or synthetic numpy PCM outputs, asserting chunk generation and sample rates.
4. **Spoken Text Cleaner Tests**: Pure text transformation tests asserting markdown removal, list flattening, and symbol expansion.
5. **Windows Boundary Testing**: Audio device selection and WASAPI/DirectSound device enumeration are tested behind platform mocks to avoid Windows hardware dependency in CI.

---

## 15. Dependency Analysis & Licences

| Package | Purpose | Category | Licence | Rationale |
|---|---|---|---|---|
| `faster-whisper` | Fast local CTranslate2 Whisper STT | Optional (`[voice]` extra) | MIT | 4x faster CPU STT than PyTorch, self-contained PyAV, zero network call. |
| `kokoro-onnx` | Fast 82M parameter neural TTS, ONNX runtime | Optional (`[voice]` extra) | MIT (code) / Apache-2.0 (weights) | Best local warm baritone voice matching §7 identity; runs on CPU with no PyTorch. |
| `soundfile` | Audio file I/O for Kokoro/STT | Optional (`[voice]` extra) | BSD-3-Clause | Standard library for reading/writing audio arrays with libsndfile wheels. |
| `openwakeword` | Local ONNX wake-word detection | Optional (`[voice]` extra) | Apache-2.0 | Low CPU (<2%) wake detection running via ONNX Runtime without cloud keys. |
| `onnxruntime` | Inference engine for Kokoro and openWakeWord | Optional (`[voice]` extra) | MIT | Cross-platform ONNX engine (already standard for local ML on Windows). |
| `sounddevice` or `pyaudio` | PortAudio bindings for microphone/speaker | Optional (`[voice]` extra) | MIT | Cross-platform audio input/output stream management. |

`kokoro-onnx` brings its own G2P stack: it depends on `phonemizer` and `espeakng-loader`, and the loader ships the compiled espeak-ng DLL and its data **inside the Windows wheel** (~9.4 MB), so the owner does not install espeak-ng by hand. `phonemizer` depends only on `joblib`, `attrs`, `dlinfo` and `typing-extensions`.

All voice dependencies are grouped under `pyproject.toml` optional dependencies:
```toml
[project.optional-dependencies]
voice = [
    "faster-whisper>=1.0.0",
    "kokoro-onnx>=0.6.1",
    "soundfile>=0.12.0",
    "openwakeword>=0.6.0",
    "onnxruntime>=1.20.0",
    "sounddevice>=0.5.0",
]
```

**No `torch` anywhere, and that is why `misaki[en]` is not on the list.** The reference stack spells TTS as `kokoro` + `misaki[en]`, and both halves reintroduce PyTorch: `kokoro` declares `torch`/`transformers`/`huggingface-hub` outright, and `misaki[en]` declares `spacy-curated-transformers`, which declares `torch>=1.12.0`. The ONNX runtime only pays off if the G2P layer comes with it, so the ONNX route uses espeak-based `phonemizer` instead of `misaki`. The `[voice]` extra must therefore never list `kokoro`, `misaki`, `spacy-curated-transformers` or `torch`; a test asserts their absence.

---

## 16. Risks, Mitigations & Resolved Open Questions

### 16.1 Risk Analysis

| Risk | Impact | Mitigation Strategy |
|---|---|---|
| **High End-to-End Latency** | User experiences pause between speech end and audio response | Stream sentence-by-sentence from Central Intelligence directly to KokoroTTS, so TTS begins on sentence 1 while sentence 2 streams from model. |
| **False Wake Activations** | CASPER activates on background TV or conversation | `openWakeWord` threshold set conservatively (0.7); secondary VAD filter validates speech presence before calling STT. |
| **PyTorch CPU Dependency Weight** | The reference `kokoro` package pulls in `torch`, `transformers` and `huggingface-hub` | **Resolved**: use the `kokoro-onnx` package, which serves the same weights through `onnxruntime` with no PyTorch at all. The install is roughly half the size and the inference stack is one runtime instead of three. |
| **Audio Device Contention on Windows** | Shared WASAPI mode locks mic device | Open audio capture streams in shared mode with explicit exception recovery. |

### 16.2 Resolution of Open Questions (ARCHITECTURE.md §12)

* **Question 6: TTS approach (local vs cloud) and specific voice identity**
  * **Recommendation**: Local neural TTS using **Kokoro-82M** with voice pack `am_michael` or `am_adam`.
  * *Reasoning*: Satisfies the §7 identity ("deep male, warm baritone, unhurried") with 100% offline local processing and zero per-character API costs.

* **Question 7: Wake-word engine and licensing**
  * **Recommendation**: **`openWakeWord`** running ONNX models.
  * *Reasoning*: Apache-2.0 licensed, 100% offline (unlike Porcupine which requires internet AccessKey verification), <2% CPU overhead.

* **Question 8: STT local vs cloud & privacy trade-off**
  * **Recommendation**: **`faster-whisper`** (`small.en`, `int8` CPU).
  * *Reasoning*: Privacy-first local processing ensures private spoken conversations never leave the user's personal machine.

* **ROADMAP 0.6: Voice Audition Decision**
  * **Audition Winner**: Kokoro `am_michael` + faster-whisper `small.en` + openWakeWord `hey_casper`.

---

## 17. Proposed Changes to Existing Files (Not Applied in This Phase)

*(The following modifications are proposed for implementation in Phase 5 by `backend-dev` once approved.)*

1. **`casper/core/config.py`**:
   * Add voice fields to `SystemConfig` (`voice_stt_provider`, `voice_stt_model`, `voice_tts_provider`, `voice_wake_provider`).
   * Add master toggles to `UserSettings` (`voice_enabled`, `push_to_talk`, `barge_in_enabled`).
2. **`pyproject.toml`**:
   * Add `[project.optional-dependencies]` section for `voice`.
3. **`casper/cli.py`**:
   * Register `VoiceSubsystem` with `Core` lifecycle if `settings.voice_enabled` is True and dependencies are present.
4. **`ROADMAP.md`**:
   * Update Phase 5 status from `Planned` to `In Progress`.

---

## 18. Interface Reference Summary

```python
# --- Subsystem Registration ---
class VoiceSubsystem(Subsystem):
    name: str = "voice"
    async def start(self) -> None: ...
    async def stop(self) -> None: ...

# --- STT Protocol ---
class SpeechToText(Protocol):
    async def transcribe(self, pcm_data: bytes, sample_rate: int = 16000) -> TranscriptionResult: ...

# --- TTS Protocol ---
class TextToSpeech(Protocol):
    async def synthesize(self, text: str, voice: str | None = None, speed: float = 1.0) -> AsyncIterator[AudioChunk]: ...

# --- Wake Word Protocol ---
class WakeWordDetector(Protocol):
    def process_frame(self, pcm_data: bytes) -> WakeEvent | None: ...

# --- Spoken Text Cleaner ---
def clean_for_speech(text: str) -> str: ...
```
