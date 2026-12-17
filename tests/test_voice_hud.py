"""M7: the combined scenario, end to end.

One voice turn reaches a gated tool, the HUD approves it, the tool runs, and
the answer is spoken back — all under one `request_id`, all visible in the
audit log.

This is the only test that would catch the HUD and the Voice disagreeing
about what happened. Everything it touches is a fake except the HTTP server
it talks to: no network, no microphone, no model, no sound card.
"""

from __future__ import annotations

import asyncio
import json
import urllib.request
from pathlib import Path

import pytest

from casper.agents.definition import AgentDefinition
from casper.agents.registry import AgentRegistry
from casper.agents.selection import AgentSelector
from casper.conversation.engine import ConversationEngine
from casper.core.config import UserSettings
from casper.core.events import EventBus
from casper.core.models import PermissionTier
from casper.core.provider_trace import ProviderCallLog
from casper.hud.server import TOKEN_HEADER, HudContext, HudServer
from casper.intelligence import (
    Availability,
    CapabilityConfidence,
    CentralIntelligence,
    ModelEntry,
    ModelRegistry,
    ModelRouter,
    RoutingConfig,
)
from casper.orchestration.orchestrator import Orchestrator
from casper.orchestration.runs import RunStore
from casper.permissions.audit import AuditLog
from casper.permissions.composite import (
    CompositeApprovalPrompt,
    HudApprovalPrompt,
    TerminalApprovalPrompt,
)
from casper.permissions.gate import PermissionGate
from casper.providers.base import Capability
from casper.providers.events import EventKind, ProviderEvent, ToolCallRequest, Usage
from casper.tools.definition import ToolDefinition
from casper.tools.executor import ToolExecutor
from casper.tools.registry import ToolRegistry
from casper.voice import VoiceSubsystem
from casper.voice.audio_io import OUTPUT_SAMPLE_RATE
from casper.voice.pipeline import BLOCKED, IDLE, VoicePipeline
from casper.voice.tts import AudioChunk


# --------------------------------------------------------------------------
# the fakes
# --------------------------------------------------------------------------


class ScriptedProvider:
    """A provider that replays one scripted round per call.

    The first round asks for a tool; the second answers from it.
    """

    name = "scripted"

    def __init__(self, script: list[list[ProviderEvent]]) -> None:
        self.script = list(script)
        self.calls = 0

    async def complete_events(self, messages, *, model=None, tools=()):
        self.calls += 1
        if self.calls > len(self.script):
            raise AssertionError("the provider was called more times than scripted")
        for event in self.script[self.calls - 1]:
            yield event

    async def capabilities(self):
        return frozenset({Capability.STREAMING, Capability.TOOLS})

    async def models(self):
        from casper.providers.base import ModelInfo

        return [ModelInfo(id="test/model")]

    async def health(self):
        from casper.core.lifecycle import Health

        return Health.UP


def text(value: str) -> ProviderEvent:
    return ProviderEvent(kind=EventKind.TEXT, text=value)


def tool_call(
    name: str, arguments: dict | None = None, call_id: str = "c-1"
) -> ProviderEvent:
    return ProviderEvent(
        kind=EventKind.TOOL_CALL,
        tool_call=ToolCallRequest(call_id=call_id, name=name, arguments=arguments or {}),
    )


def usage(prompt: int = 12, completion: int = 8) -> ProviderEvent:
    return ProviderEvent(
        kind=EventKind.USAGE,
        usage=Usage(
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=prompt + completion,
        ),
    )


class FakeOutput:
    """A speaker that records what it was given."""

    def __init__(self) -> None:
        self.chunks: list[bytes] = []
        self._playing = False

    async def play_pcm_stream(self, chunk_stream, sample_rate: int = OUTPUT_SAMPLE_RATE):
        self._playing = True
        try:
            async for chunk in chunk_stream:
                self.chunks.append(chunk)
        finally:
            self._playing = False

    def stop_playback(self) -> None:
        self._playing = False

    @property
    def is_playing(self) -> bool:
        return self._playing


class FakeTTS:
    """A synth that records the text it was asked to speak."""

    def __init__(self) -> None:
        self.spoken: list[str] = []

    async def synthesize(self, text: str, voice: str | None = None, speed: float = 1.0):
        self.spoken.append(text)
        yield AudioChunk(pcm_bytes=b"PCM:" + text.encode(), is_final=True)


class FakeSTT:
    """A transcriber that returns what it was told to."""

    def __init__(self, text: str = "hello there") -> None:
        self._text = text

    async def transcribe(self, pcm_data: bytes, sample_rate: int = 16000):
        from casper.voice.stt import TranscriptionResult

        return TranscriptionResult(
            text=self._text,
            language="en",
            confidence=0.9,
            duration_seconds=1.0,
        )


def a_sensitive_tool(runs: list) -> ToolDefinition:
    """A tool that asks the owner, and records that it ran."""

    def handler(arguments, scope):
        runs.append(dict(arguments))
        return "the file says: hello"

    return ToolDefinition(
        name="write_file",
        description="writes a file",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
        },
        tier=PermissionTier.CRITICAL,
        scope="project",
        handler=handler,
        target_detail=lambda arguments, scope=None: (
            f"write: {arguments.get('path', '?')}"
        ),
    )


# --------------------------------------------------------------------------
# the harness
# --------------------------------------------------------------------------


class EventStream:
    """A browser's event stream: open it, hold it, close it.

    The real thing is a `fetch` on `/events` with the token in the query
    string. This is the same, at the socket level, because the point of
    these tests is that the *server* behaves — not that a browser is
    involved.
    """

    def __init__(self, port: int, token: str) -> None:
        self._port = port
        self._token = token
        self._reader = None
        self._writer = None

    async def open(self) -> bytes:
        """Connect, and read the response head."""
        self._reader, self._writer = await asyncio.open_connection(
            "127.0.0.1", self._port
        )
        self._writer.write(
            (
                f"GET /events?token={self._token} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self._port}\r\n"
                "\r\n"
            ).encode("utf-8")
        )
        await self._writer.drain()
        return await self._reader.readuntil(b"\r\n\r\n")

    async def close(self) -> None:
        """Go away, the way a closed browser tab does."""
        if self._writer is None:
            return
        try:
            self._writer.transport.abort()
        except Exception:
            try:
                self._writer.close()
            except Exception:
                pass


class Harness:
    """A whole session: voice, HUD, gate, audit, bus, intelligence."""

    def __init__(
        self,
        tmp_path: Path,
        *,
        script: list[list[ProviderEvent]],
        bus: EventBus | None = None,
        terminal_answer: bool = False,
    ) -> None:
        self.bus = bus or EventBus()
        self.runs = RunStore()
        self.provider_calls = ProviderCallLog()
        self.audit = AuditLog()
        self.tool_runs: list[dict] = []
        self.terminal_asked: list[str] = []
        self.terminal_answer = terminal_answer

        # The provider's first round asks for the gated tool; the second
        # answers from what the tool returned.
        provider = ScriptedProvider(script)
        engine = ConversationEngine(
            provider,
            model="test/model",
            provider_calls=self.provider_calls,
        )

        tools = ToolRegistry()
        tools.register(a_sensitive_tool(self.tool_runs))

        agents = AgentRegistry()
        agents.register(
            AgentDefinition(
                name="writer",
                description="writes files",
                tools=("write_file",),
                is_default=True,
            )
        )

        # The approval prompt: the HUD when a browser is attached, the
        # terminal otherwise. Exactly one surface is ever asked.
        self.approval = HudApprovalPrompt(
            lambda type_, data, request_id: self.bus.emit(
                type_, data, request_id=request_id
            )
        )

        async def terminal_ask(tool, tier, detail):
            self.terminal_asked.append(detail)
            return self.terminal_answer

        composite = CompositeApprovalPrompt(
            hud=self.approval,
            terminal=TerminalApprovalPrompt(terminal_ask),
            publish=(
                lambda type_, data, request_id: self.bus.emit(
                    type_, data, request_id=request_id
                )
            ),
        )
        self.gate = PermissionGate(
            composite, audit=self.audit, bus=self.bus, timeout_seconds=10.0
        )

        executor = ToolExecutor(tools, scopes={"project": tmp_path})
        orchestrator = Orchestrator(
            provider=engine.provider,
            tools=tools,
            gate=self.gate,
            executor=executor,
            system_prompt=engine.system_prompt,
            provider_calls=self.provider_calls,
            bus=self.bus,
        )

        registry = ModelRegistry()
        registry.add(
            ModelEntry(
                id="test/model",
                provider="test",
                display_name="Test",
                streaming=True,
                tools=True,
                availability=Availability.AVAILABLE,
                confidence=CapabilityConfidence.VERIFIED,
            )
        )
        router = ModelRouter(registry, RoutingConfig(default="test/model"))

        self.intelligence = CentralIntelligence(
            engine,
            router,
            orchestrator=orchestrator,
            selector=AgentSelector(agents),
            bus=self.bus,
            runs=self.runs,
            provider_calls=self.provider_calls,
        )

        # The HUD server, bound to the same objects the terminal uses.
        self.voice = VoiceSubsystem(settings=UserSettings(), bus=self.bus)
        self.server = HudServer(
            HudContext(
                bus=self.bus,
                audit=self.audit,
                runs=self.runs,
                provider_calls=self.provider_calls,
                intelligence=self.intelligence,
                voice=self.voice,
                approval=self.approval,
            ),
            port=0,
        )
        self.voice.bind(intelligence=self.intelligence, conversation_id="conv-1")

        self.output = FakeOutput()
        self.tts = FakeTTS()
        self.states: list[str] = []
        self.voice._pipeline = VoicePipeline(
            stt=FakeSTT(),
            tts=self.tts,
            output=self.output,
            on_state=self._on_state,
        )
        # The voice watches the bus so it can say that a question is
        # outstanding. It never answers one.
        self.voice.watch_bus()

        self.stream: EventStream | None = None

    # -- the session -------------------------------------------------------

    def _on_state(self, state: str) -> None:
        """Record the voice's state, and tell the subsystem.

        The subsystem's own state is what the HUD reads, so the pipeline's
        states are forwarded to it rather than only recorded here.
        """
        self.states.append(state)
        self.voice._set_state(state)

    async def open_panel(self) -> None:
        """Attach a browser: the panel becomes a surface the owner can use."""
        self.stream = EventStream(self.server.port, self.server.token)
        await self.stream.open()
        await asyncio.sleep(0.05)
        assert self.approval.healthy is True

    async def close_panel(self) -> None:
        """The browser goes away."""
        if self.stream is not None:
            await self.stream.close()
            self.stream = None

    async def start(self) -> None:
        await self.server.start()

    async def stop(self) -> None:
        await self.close_panel()
        await self.voice.stop()
        await self.server.stop()

    async def answer(self, prompt_id: str, decision: str = "approved") -> dict:
        """Answer a question, the way the panel does."""
        return await self.post(
            f"/api/permissions/{prompt_id}/answer",
            {"decision": decision, "prompt_id": prompt_id},
        )

    async def post(self, path: str, payload: dict) -> dict:
        """POST to the HUD, the way the browser does."""
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.server.port}{path}",
            data=body,
            headers={
                TOKEN_HEADER: self.server.token,
                "Content-Type": "application/json",
            },
            method="POST",
        )

        def fetch():
            with urllib.request.urlopen(request, timeout=5.0) as response:
                return json.loads(response.read().decode("utf-8"))

        return await asyncio.to_thread(fetch)

    async def get(self, path: str) -> dict:
        """GET from the HUD, the way the browser does."""
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.server.port}{path}",
            headers={TOKEN_HEADER: self.server.token},
        )

        def fetch():
            with urllib.request.urlopen(request, timeout=5.0) as response:
                return json.loads(response.read().decode("utf-8"))

        return await asyncio.to_thread(fetch)

    async def wait_for_prompt(self, timeout: float = 5.0):
        """Wait for the panel to have a question on it."""
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            pending = self.approval.pending
            if pending:
                return pending
            await asyncio.sleep(0.01)
        return self.approval.pending

    async def wait_for_no_prompt(self, timeout: float = 15.0) -> bool:
        """Wait for the outstanding question to be resolved."""
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            if not self.approval.pending:
                return True
            await asyncio.sleep(0.05)
        return False


def the_script(payload: str = "hello") -> list[list[ProviderEvent]]:
    """The provider's script: ask for the tool, then answer."""
    return [
        [
            tool_call(
                "write_file",
                {"path": "note.txt", "content": payload},
            )
        ],
        [text("I wrote the note."), usage()],
    ]


# --------------------------------------------------------------------------
# the scenario
# --------------------------------------------------------------------------


class TestTheCombinedScenario:
    """One spoken turn, one gated tool, one HUD approval, one answer."""

    async def test_the_whole_turn_works_end_to_end(self, tmp_path):
        harness = Harness(tmp_path, script=the_script("MY SECRET PAYLOAD"))
        await harness.start()
        await harness.open_panel()
        try:
            turn = asyncio.create_task(
                harness.voice.handle_request(
                    "write a note for me", request_id="req-m7"
                )
            )
            pending = await harness.wait_for_prompt()
            assert pending, "the panel never got the question"

            prompt_id = list(pending)[0]
            assert pending[prompt_id].tool == "write_file"
            assert pending[prompt_id].request_id == "req-m7"

            # The owner approves, in the panel.
            answered = await harness.answer(prompt_id)
            assert answered["ok"] is True

            answer = await asyncio.wait_for(turn, timeout=10.0)

            # The answer came back, as text and as speech.
            assert answer == "I wrote the note."
            assert harness.tts.spoken == ["I wrote the note."]

            # The tool ran, once, with the arguments the model asked for.
            assert harness.tool_runs == [
                {"path": "note.txt", "content": "MY SECRET PAYLOAD"}
            ]

            # The tool was approved by the owner, and only by the owner.
            assert len(harness.audit.entries) == 1
            entry = harness.audit.entries[0]
            assert entry.tool == "write_file"
            assert entry.decision.value == "approved"
            assert entry.request_id == "req-m7"
            # The terminal was never asked: exactly one surface is asked.
            assert harness.terminal_asked == []

            # The voice noticed that a question was outstanding, and that it
            # was answered.
            assert BLOCKED in harness.states
            assert harness.states[-1] == IDLE
        finally:
            await harness.stop()

    async def test_the_hud_approval_panel_answers_the_question(self, tmp_path):
        """The snapshot the browser reads shows the outstanding question."""
        harness = Harness(tmp_path, script=the_script())
        await harness.start()
        await harness.open_panel()
        try:
            turn = asyncio.create_task(
                harness.voice.handle_request(
                    "write a note for me", request_id="req-m7"
                )
            )
            pending = await harness.wait_for_prompt()
            assert pending, "the panel never got the question"
            prompt_id = list(pending)[0]

            snapshot = await harness.get("/api/snapshot")
            shown = snapshot["data"]["permissions"]["pending"]
            assert len(shown) == 1
            assert shown[0]["prompt_id"] == prompt_id
            assert shown[0]["tool"] == "write_file"
            assert shown[0]["request_id"] == "req-m7"

            await harness.answer(prompt_id)
            answer = await asyncio.wait_for(turn, timeout=10.0)
            assert answer == "I wrote the note."
            assert harness.tool_runs == [{"path": "note.txt", "content": "hello"}]
        finally:
            await harness.stop()

    async def test_the_voice_never_answers_the_question(self, tmp_path):
        """The voice path has no way to approve anything.

        The subsystem is a subscriber of the bus, not a publisher of
        decisions: it hears that a question exists and says so, and that is
        all. The approval came from the HUD endpoint, over HTTP.
        """
        harness = Harness(tmp_path, script=the_script())
        await harness.start()
        await harness.open_panel()
        try:
            turn = asyncio.create_task(
                harness.voice.handle_request(
                    "write a note for me", request_id="req-m7"
                )
            )
            pending = await harness.wait_for_prompt()
            prompt_id = list(pending)[0]
            await harness.answer(prompt_id)
            await asyncio.wait_for(turn, timeout=10.0)
        finally:
            await harness.stop()

        # Nothing in the voice package can make a decision at all.
        forbidden = ("answer", "approve", "decide", "allow", "deny", "consent")
        for klass in (VoiceSubsystem, VoicePipeline):
            names = [name for name in dir(klass) if not name.startswith("_")]
            for name in names:
                assert not any(
                    name.lower().startswith(word) for word in forbidden
                ), f"{klass.__name__}.{name} looks like a decision path"

        # And the decision that was recorded came from the gate, out of the
        # HUD's answer — not out of anything the voice said.
        assert harness.audit.entries[0].decision.value == "approved"
        assert harness.audit.entries[0].reason == "you said yes"

    async def test_a_hud_that_disconnects_never_approves_anything(self, tmp_path):
        """A closed panel is a denial, exactly as a timeout is."""
        harness = Harness(tmp_path, script=the_script())
        await harness.start()
        await harness.open_panel()
        try:
            turn = asyncio.create_task(
                harness.voice.handle_request(
                    "write a note for me", request_id="req-m7"
                )
            )
            pending = await harness.wait_for_prompt()
            assert pending, "the panel never got the question"

            # The browser goes away. The server notices, and the outstanding
            # question is denied — an unanswered question is not consent.
            await harness.close_panel()
            assert await harness.wait_for_no_prompt()

            await asyncio.wait_for(turn, timeout=10.0)
            assert harness.tool_runs == []
            assert harness.audit.entries[0].decision.value == "denied"
        finally:
            await harness.stop()

    async def test_everything_carries_the_same_request_id(self, tmp_path):
        """One turn, one correlation ID, from the first event to the last."""
        bus = EventBus()
        queue = bus.subscribe()

        harness = Harness(tmp_path, script=the_script("MY SECRET PAYLOAD"), bus=bus)
        await harness.start()
        await harness.open_panel()
        try:
            turn = asyncio.create_task(
                harness.voice.handle_request(
                    "write a note for me", request_id="req-m7"
                )
            )
            pending = await harness.wait_for_prompt()
            prompt_id = list(pending)[0]
            await harness.answer(prompt_id)
            await asyncio.wait_for(turn, timeout=10.0)
        finally:
            await harness.stop()

        events = []
        while not queue.empty():
            events.append(queue.get_nowait())

        types = [event.type for event in events]
        assert "request.started" in types
        assert "permission.pending" in types
        assert "permission.decision" in types
        assert "tool.call" in types
        assert "request.finished" in types

        # Everything the turn produced carries the same request id. The
        # voice state events do not: they belong to no request.
        request_events = [
            event for event in events if event.type != "voice.state"
        ]
        assert request_events, "the turn produced no request events"
        for event in request_events:
            assert event.request_id == "req-m7", event.type

        # And the request that started it came from the voice.
        started = next(
            event for event in events if event.type == "request.started"
        )
        assert started.data["source"] == "voice"

    async def test_the_payload_never_reaches_the_panel_or_the_audit_log(
        self, tmp_path
    ):
        """The content a file is written with is masked everywhere."""
        harness = Harness(tmp_path, script=the_script("MY SECRET PAYLOAD"))
        await harness.start()
        await harness.open_panel()
        try:
            turn = asyncio.create_task(
                harness.voice.handle_request(
                    "write a note for me", request_id="req-m7"
                )
            )
            pending = await harness.wait_for_prompt()
            prompt_id = list(pending)[0]
            snapshot = await harness.get("/api/snapshot")
            shown = snapshot["data"]["permissions"]["pending"][0]
            assert shown["arguments"]["content"] == "***REDACTED***"
            await harness.answer(prompt_id)
            await asyncio.wait_for(turn, timeout=10.0)
        finally:
            await harness.stop()

        # The audit log holds the decision, not the payload.
        assert harness.audit.entries[0].arguments["content"] == "***REDACTED***"
        assert "MY SECRET PAYLOAD" not in json.dumps(
            harness.audit.entries[0].to_dict()
        )

        # The tool itself got the real content: the redaction is a
        # projection, not a change to what CASPER does.
        assert harness.tool_runs[0]["content"] == "MY SECRET PAYLOAD"

    async def test_the_run_is_kept_and_findable_by_its_request_id(self, tmp_path):
        """The agent monitor's content: the run, indexed by the request."""
        harness = Harness(tmp_path, script=the_script())
        await harness.start()
        await harness.open_panel()
        try:
            turn = asyncio.create_task(
                harness.voice.handle_request(
                    "write a note for me", request_id="req-m7"
                )
            )
            pending = await harness.wait_for_prompt()
            await harness.answer(list(pending)[0])
            await asyncio.wait_for(turn, timeout=10.0)

            run = harness.runs.get("req-m7")
            assert run is not None
            assert run.agent == "writer"
            assert run.request_id == "req-m7"
            assert len(run.tool_calls) == 1
            assert len(run.decisions) == 1

            # And the HUD reads the same run.
            payload = await harness.get("/api/runs/req-m7")
            assert payload["data"]["request_id"] == "req-m7"
            assert payload["data"]["agent"] == "writer"
        finally:
            await harness.stop()


class TestTheVoiceWithoutTheHud:
    """The terminal keeps working when the HUD is not there."""

    async def test_the_terminal_answers_when_no_panel_is_attached(self, tmp_path):
        harness = Harness(
            tmp_path, script=the_script(), terminal_answer=True
        )
        await harness.start()
        try:
            # The HUD is running, but no browser has connected: the panel is
            # not a surface the owner can answer on.
            assert harness.approval.healthy is False

            answer = await harness.voice.handle_request(
                "write a note for me", request_id="req-m7"
            )
            assert answer == "I wrote the note."

            # The terminal was asked — exactly once — and its answer stood.
            assert len(harness.terminal_asked) == 1
            assert "note.txt" in harness.terminal_asked[0]
            assert harness.tool_runs == [{"path": "note.txt", "content": "hello"}]
            assert harness.audit.entries[0].decision.value == "approved"
        finally:
            await harness.stop()

    async def test_a_terminal_refusal_is_a_denial(self, tmp_path):
        harness = Harness(
            tmp_path, script=the_script(), terminal_answer=False
        )
        await harness.start()
        try:
            await harness.voice.handle_request(
                "write a note for me", request_id="req-m7"
            )
        finally:
            await harness.stop()

        assert len(harness.terminal_asked) == 1
        assert harness.tool_runs == []
        assert harness.audit.entries[0].decision.value == "denied"

    async def test_the_cli_keeps_working_without_the_voice_extra(self):
        """`import casper.voice` works with no voice dependency installed."""
        import sys

        import casper.voice  # noqa: F401

        for module in (
            "faster_whisper",
            "kokoro_onnx",
            "openwakeword",
            "sounddevice",
            "torch",
        ):
            assert module not in sys.modules
