"""Tests for the core support the Voice and HUD teams build against.

These cover the pieces the integration plan called out as gaps: the
`request_id` correlation on a permission decision, the retained run
history, the provider-call projection's redaction policy, the settings
serialisation fix, the event bus, and the composite approval prompt.

The approval prompt is the one with the most security weight, so it gets
the most attention: a HUD that approves what the owner did not approve is
the failure that matters.
"""

from __future__ import annotations

import asyncio
import json
import socket
import urllib.error
import urllib.request

import pytest

from casper.conversations import ConversationManager, SQLiteConversationStore
from casper.core.config import ConfigError, UserSettings
from casper.core.events import Event, EventBus
from casper.core.logging import clear_secrets, register_secret
from casper.core.models import (
    Decision,
    Message,
    PermissionDecision,
    PermissionTier,
    Request,
    Role,
    ToolCall,
)
from casper.core.provider_trace import ProviderCallLog, redact_for_display
from casper.hud.server import TOKEN_HEADER, HudContext, HudServer
from casper.orchestration.history import RunHistory
from casper.orchestration.runs import RunStore
from casper.permissions.audit import AuditLog
from casper.permissions.composite import (
    CompositeApprovalPrompt,
    HudApprovalPrompt,
    TerminalApprovalPrompt,
)
from casper.permissions.gate import PermissionGate
from casper.tools.definition import ToolDefinition


def a_call(name: str = "files-write", **arguments) -> ToolCall:
    """A tool call, as the orchestrator would build it."""
    return ToolCall(call_id="c-1", name=name, arguments=dict(arguments), agent="writer")


def a_tool(tier: PermissionTier = PermissionTier.SENSITIVE) -> ToolDefinition:
    """A tool definition, as the registry would hold it."""
    return ToolDefinition(
        name="files-write",
        description="writes a file",
        parameters={"type": "object"},
        tier=tier,
    )


class _RecordingBus:
    """A bus that keeps what it was given, for a test to inspect."""

    def __init__(self, inner, published: list) -> None:
        self._inner = inner
        self._published = published

    def emit(self, type_: str, data=None, *, request_id: str = "") -> None:
        self._published.append((type_, dict(data or {}), request_id))
        self._inner.emit(type_, data, request_id=request_id)


class TestThePermissionDecisionCorrelation:
    """A decision says which request caused it."""

    async def test_the_request_id_reaches_the_decision(self):
        """The gate is told the request ID, and records it."""
        class AlwaysYes:
            async def ask(self, tool, tier, detail):
                return True

        gate = PermissionGate(AlwaysYes())
        decision = await gate.check(
            a_call(), a_tool(), request_id="r-771"
        )
        assert decision.request_id == "r-771"

    async def test_the_correlation_id_is_used_when_none_is_given(self):
        """Without an explicit ID, the one in effect is used.

        The gate is called from inside a run, which binds one; a decision
        that recorded "-" would be a decision that could not be traced.
        """
        from casper.core.logging import correlated

        class AlwaysYes:
            async def ask(self, tool, tier, detail):
                return True

        gate = PermissionGate(AlwaysYes())
        with correlated("r-999"):
            decision = await gate.check(a_call(), a_tool())
        assert decision.request_id == "r-999"

    async def test_the_audit_entry_carries_it(self):
        """And the audit log keeps it, so the file can be traced too."""
        class AlwaysYes:
            async def ask(self, tool, tier, detail):
                return True

        audit = AuditLog()
        gate = PermissionGate(AlwaysYes(), audit=audit)
        await gate.check(a_call(), a_tool(), request_id="r-771")
        assert audit.entries[0].request_id == "r-771"
        assert audit.entries[0].to_dict()["request_id"] == "r-771"


class TestTheQuestionCorrelation:
    """A decision says which *question* it answered.

    The request id says which turn the decision belongs to. A turn can ask
    about the same tool twice, and a surface that matches the decision on
    the tool alone would remove both questions when only one was answered.
    """

    async def test_the_decision_names_the_question(self):
        class AlwaysYes:
            async def ask(self, tool, tier, detail):
                return True

        gate = PermissionGate(AlwaysYes())
        decision = await gate.check(a_call(), a_tool(), request_id="r-771")
        assert decision.prompt_id

    async def test_each_question_gets_its_own_name(self):
        """Two questions, two names — never one name for both."""
        class AlwaysYes:
            async def ask(self, tool, tier, detail):
                return True

        gate = PermissionGate(AlwaysYes())
        first = await gate.check(a_call(), a_tool())
        second = await gate.check(a_call(), a_tool())
        assert first.prompt_id != second.prompt_id

    async def test_the_event_carries_the_question_name(self):
        """The name travels on the event, so a surface can match on it."""
        published = []

        class AlwaysYes:
            async def ask(self, tool, tier, detail):
                return True

        gate = PermissionGate(
            AlwaysYes(),
            bus=_RecordingBus(EventBus(), published),
        )
        decision = await gate.check(a_call(), a_tool(), request_id="r-771")
        events = [p for p in published if p[0] == "permission.decision"]
        assert len(events) == 1
        assert events[0][1]["prompt_id"] == decision.prompt_id

    async def test_the_audit_entry_carries_the_question_name(self):
        class AlwaysYes:
            async def ask(self, tool, tier, detail):
                return True

        audit = AuditLog()
        gate = PermissionGate(AlwaysYes(), audit=audit)
        decision = await gate.check(a_call(), a_tool())
        assert audit.entries[0].prompt_id == decision.prompt_id

    async def test_the_hud_question_uses_the_name_the_gate_gave_it(self):
        """The card on the panel and the decision share one name.

        This is what lets the HUD remove exactly the card that was
        answered, instead of guessing from the tool name.
        """
        hud = HudApprovalPrompt(lambda *_: None)
        hud.set_healthy(True)
        composite = CompositeApprovalPrompt(hud=hud)
        gate = PermissionGate(composite)

        task = asyncio.create_task(gate.check(a_call(), a_tool()))
        await asyncio.sleep(0.05)
        pending = list(hud.pending.values())
        assert len(pending) == 1
        hud.answer(pending[0].prompt_id, True)
        decision = await asyncio.wait_for(task, timeout=1.0)
        assert decision.prompt_id == pending[0].prompt_id


class TestTheRetainedRunHistory:
    """The runs are kept, indexed by request."""

    def test_a_run_is_found_by_its_request_id(self):
        store = RunStore()
        history = RunHistory(agent="researcher", request_id="r-1")
        store.record(history)
        assert store.get("r-1") is history

    def test_an_unknown_request_id_finds_nothing(self):
        store = RunStore()
        assert store.get("r-nope") is None

    def test_the_oldest_run_is_dropped_first(self):
        store = RunStore(limit=2)
        for index in range(3):
            store.record(RunHistory(agent="a", request_id=f"r-{index}"))
        assert store.get("r-0") is None
        assert store.get("r-2") is not None

    def test_a_run_without_a_request_id_is_not_indexed(self):
        store = RunStore()
        store.record(RunHistory(agent="a"))
        assert store.recent() == []


class TestTheProviderCallProjection:
    """What was sent to the provider, shown under its own redaction policy."""

    def setup_method(self):
        clear_secrets()

    def teardown_method(self):
        clear_secrets()

    def test_a_message_body_is_shown(self):
        """The `content` key is the one a message body arrives under.

        The blanket `redact()` would mask it, which would defeat the whole
        point of the projection.
        """
        messages = [Message(role=Role.USER, content="summarise the roadmap")]
        projected = ProviderCallLog().record(
            "r-1", model="m", messages=messages
        ).messages
        assert projected[0]["content"] == "summarise the roadmap"

    def test_a_registered_secret_is_masked_anywhere(self):
        """A secret's value is masked wherever it appears."""
        register_secret("sk-super-secret-value")
        messages = [Message(role=Role.USER, content="my key is sk-super-secret-value")]
        projected = ProviderCallLog().record(
            "r-1", model="m", messages=messages
        ).messages
        assert "sk-super-secret-value" not in projected[0]["content"]
        assert "REDACTED" in projected[0]["content"]

    def test_a_credential_key_is_masked_entirely(self):
        """A credential-bearing key is masked, whatever it holds."""
        masked = redact_for_display({"api_key": "anything at all"})
        assert masked["api_key"] == "***REDACTED***"

    def test_the_projection_is_read_only(self):
        """The projection holds plain data, not live objects."""
        log = ProviderCallLog()
        call = log.record("r-1", model="m", messages=[Message(role=Role.USER, content="hi")])
        assert isinstance(call.to_dict()["messages"], list)
        assert isinstance(call.to_dict()["messages"][0], dict)

    def test_the_calls_are_found_by_request_id(self):
        log = ProviderCallLog()
        log.record("r-1", model="m", messages=[])
        log.record("r-2", model="m", messages=[])
        assert log.get("r-2") is not None
        assert log.get("r-3") is None

    def test_every_round_of_a_request_is_kept(self):
        """A tool-using turn makes two calls under one request id.

        The first asks for the tool, the second carries the result. A map
        keyed by the request id would keep only the second, and the trace
        would not show what asked for the tool.
        """
        log = ProviderCallLog()
        log.record("r-1", model="m", messages=[Message(role=Role.USER, content="one")])
        log.record("r-1", model="m", messages=[Message(role=Role.USER, content="two")])

        rounds = log.for_request("r-1")
        assert len(rounds) == 2
        assert [round.messages[0]["content"] for round in rounds] == ["one", "two"]
        # Each round has its own id, so they are distinguishable.
        assert rounds[0].call_id != rounds[1].call_id


class TestTheSettingsSerialisation:
    """A setting added later must survive a write."""

    def test_every_field_is_written(self, tmp_path):
        settings = UserSettings(voice_enabled=True, push_to_talk=False)
        path = tmp_path / "settings.json"
        settings.save(path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw["voice_enabled"] is True
        assert raw["push_to_talk"] is False
        assert raw["barge_in_enabled"] is False

    def test_what_is_written_can_be_read_back(self, tmp_path):
        """The round trip holds: no setting is lost on the way."""
        path = tmp_path / "settings.json"
        original = UserSettings(
            voice="am_michael", voice_speed=1.4, voice_enabled=True
        )
        original.save(path)
        assert UserSettings.load(path) == original

    def test_a_partial_update_keeps_the_other_fields(self):
        updated = UserSettings(voice_speed=1.2).replace({"voice_enabled": True})
        assert updated.voice_speed == 1.2
        assert updated.voice_enabled is True
        assert updated.default_model is None

    def test_an_unknown_setting_is_refused(self):
        with pytest.raises(ConfigError):
            UserSettings().replace({"not_a_setting": 1})


class TestTheEventBus:
    """Events reach the surfaces."""

    async def test_a_subscriber_receives_an_event(self):
        bus = EventBus()
        queue = bus.subscribe()
        bus.emit("text.delta", {"delta": "hi"}, request_id="r-1")
        event = await asyncio.wait_for(queue.get(), timeout=1.0)
        assert event.type == "text.delta"
        assert event.data["delta"] == "hi"
        assert event.request_id == "r-1"

    async def test_two_subscribers_both_receive_it(self):
        bus = EventBus()
        first = bus.subscribe()
        second = bus.subscribe()
        bus.emit("text.delta", {"delta": "hi"})
        assert (await asyncio.wait_for(first.get(), timeout=1.0)).type == "text.delta"
        assert (await asyncio.wait_for(second.get(), timeout=1.0)).type == "text.delta"

    def test_a_dead_subscriber_does_not_break_the_core(self):
        """Publishing never raises, whatever a subscriber does."""
        bus = EventBus()
        bus.subscribe()
        bus.emit("text.delta", {"delta": "hi"})

    def test_the_event_carries_the_correlation_id(self):
        event = Event(type="text.delta", request_id="r-1")
        assert event.to_dict()["request_id"] == "r-1"

    def test_an_event_without_a_request_says_none(self):
        """A health change belongs to no request."""
        event = Event(type="subsystem.health", data={"name": "voice"})
        assert event.to_dict()["request_id"] is None


class TestTheCompositeApprovalPrompt:
    """One question, one surface."""

    async def test_the_hud_is_asked_when_it_is_attached(self):
        asked = []

        class RecordingTerminal:
            async def ask(self, tool, tier, detail):
                asked.append("terminal")
                return True

        hud = HudApprovalPrompt(lambda *_: None)
        hud.set_healthy(True)
        composite = CompositeApprovalPrompt(
            hud=hud, terminal=RecordingTerminal()
        )
        task = asyncio.create_task(
            composite.ask("files.write", PermissionTier.SENSITIVE, "C:/a.txt")
        )
        await asyncio.sleep(0.05)
        pending = list(hud.pending.values())
        assert len(pending) == 1
        assert pending[0].detail == "C:/a.txt"
        assert hud.answer(pending[0].prompt_id, True) is True
        assert await asyncio.wait_for(task, timeout=1.0) is True
        assert asked == []

    async def test_the_terminal_is_asked_when_the_hud_is_absent(self):
        asked = []

        class RecordingTerminal:
            async def ask(self, tool, tier, detail):
                asked.append(detail)
                return True

        composite = CompositeApprovalPrompt(terminal=RecordingTerminal())
        assert (
            await composite.ask("files.write", PermissionTier.SENSITIVE, "C:/a.txt")
            is True
        )
        assert asked == ["C:/a.txt"]

    async def test_an_unhealthy_hud_falls_back_to_the_terminal(self):
        """The owner must never be left with no way to say yes."""
        asked = []

        class RecordingTerminal:
            async def ask(self, tool, tier, detail):
                asked.append(detail)
                return True

        hud = HudApprovalPrompt(lambda *_: None)
        hud.set_healthy(False)
        composite = CompositeApprovalPrompt(hud=hud, terminal=RecordingTerminal())
        assert (
            await composite.ask("files.write", PermissionTier.SENSITIVE, "C:/a.txt")
            is True
        )
        assert asked == ["C:/a.txt"]

    async def test_a_disconnect_denies_the_outstanding_question(self):
        """A closed panel is a denial, exactly as a timeout is.

        This is the rule that stops an unanswered question from becoming
        consent.
        """
        hud = HudApprovalPrompt(lambda *_: None)
        hud.set_healthy(True)
        composite = CompositeApprovalPrompt(hud=hud)
        task = asyncio.create_task(
            composite.ask("files.write", PermissionTier.CRITICAL, "C:/a.txt")
        )
        await asyncio.sleep(0.05)
        assert len(hud.pending) == 1
        hud.deny_all()
        assert await asyncio.wait_for(task, timeout=1.0) is False

    async def test_an_answer_arriving_late_is_refused(self):
        """A decision that has been made cannot be reopened."""
        hud = HudApprovalPrompt(lambda *_: None)
        hud.set_healthy(True)
        composite = CompositeApprovalPrompt(hud=hud)
        task = asyncio.create_task(
            composite.ask("files.write", PermissionTier.CRITICAL, "C:/a.txt")
        )
        await asyncio.sleep(0.05)
        prompt_id = list(hud.pending)[0]
        assert hud.answer(prompt_id, True) is True
        assert await asyncio.wait_for(task, timeout=1.0) is True
        # The prompt is gone, so a second answer has nothing to answer.
        assert hud.answer(prompt_id, False) is False

    async def test_no_surface_at_all_is_a_denial(self):
        """No way to ask means the tool was not run."""
        composite = CompositeApprovalPrompt()
        assert (
            await composite.ask("files.write", PermissionTier.CRITICAL, "C:/a.txt")
            is False
        )

    async def test_the_gate_records_the_hud_answer_like_any_other(self):
        """One audit entry, whether the answer came from the HUD or the terminal."""
        audit = AuditLog()
        hud = HudApprovalPrompt(lambda *_: None)
        hud.set_healthy(True)
        composite = CompositeApprovalPrompt(hud=hud)
        gate = PermissionGate(composite, audit=audit)

        async def answer_the_prompt():
            await asyncio.sleep(0.05)
            prompt_id = list(hud.pending)[0]
            hud.answer(prompt_id, True)

        task = asyncio.create_task(answer_the_prompt())
        decision = await gate.check(
            a_call(), a_tool(PermissionTier.CRITICAL), detail="C:/a.txt"
        )
        await task
        assert decision.decision is Decision.APPROVED
        assert len(audit.entries) == 1
        assert audit.entries[0].decision is Decision.APPROVED


class TestThePermissionEvents:
    """A pending question is visible on the bus, whichever surface is asked.

    Voice learns that the owner is being asked something so it can speak a
    notice. It never gets the ability to answer — only the surfaces that
    are being asked can answer.
    """

    async def test_the_terminal_question_is_announced_on_the_bus(self):
        published = []

        class RecordingTerminal:
            async def ask(self, tool, tier, detail):
                return True

        composite = CompositeApprovalPrompt(
            terminal=RecordingTerminal(),
            publish=lambda type_, data, request_id: published.append(
                (type_, data, request_id)
            ),
        )
        await composite.ask_with_context(
            "files.write",
            PermissionTier.SENSITIVE,
            "C:/a.txt",
            {"path": "C:/a.txt"},
            "req-1",
        )
        assert len(published) == 1
        type_, data, request_id = published[0]
        assert type_ == "permission.pending"
        assert data["tool"] == "files.write"
        assert data["detail"] == "C:/a.txt"
        assert data["surface"] == "terminal"
        assert request_id == "req-1"

    async def test_the_hud_question_is_announced_by_the_hud(self):
        """Exactly one announcement per question.

        The HUD's own announcement carries the prompt id it needs to
        answer, so the composite must not add a second one — the HUD would
        render two approval cards for one question.
        """
        published = []

        class RecordingTerminal:
            async def ask(self, tool, tier, detail):
                return True

        hud = HudApprovalPrompt(
            lambda type_, data, request_id: published.append(
                (type_, data, request_id)
            )
        )
        hud.set_healthy(True)
        composite = CompositeApprovalPrompt(
            hud=hud,
            terminal=RecordingTerminal(),
            publish=lambda type_, data, request_id: published.append(
                (type_, data, request_id)
            ),
        )
        task = asyncio.create_task(
            composite.ask_with_context(
                "files.write",
                PermissionTier.CRITICAL,
                "C:/a.txt",
                {},
                "req-1",
            )
        )
        await asyncio.sleep(0.05)
        hud.answer(list(hud.pending)[0], True)
        assert await asyncio.wait_for(task, timeout=1.0) is True
        pending = [p for p in published if p[0] == "permission.pending"]
        assert len(pending) == 1
        assert pending[0][1]["surface"] == "hud"
        assert pending[0][1]["prompt_id"]

    async def test_the_gate_publishes_the_decision(self):
        published = []

        class RecordingTerminal:
            async def ask(self, tool, tier, detail):
                return True

        composite = CompositeApprovalPrompt(terminal=RecordingTerminal())
        gate = PermissionGate(
            composite,
            bus=_RecordingBus(EventBus(), published),
        )
        decision = await gate.check(
            a_call(), a_tool(PermissionTier.SENSITIVE), detail="C:/a.txt",
            request_id="req-2",
        )
        assert decision.decision is Decision.APPROVED
        decisions = [p for p in published if p[0] == "permission.decision"]
        assert len(decisions) == 1
        assert decisions[0][1]["tool"] == "files-write"
        assert decisions[0][1]["decision"] == "approved"
        assert decisions[0][2] == "req-2"

    async def test_a_broken_bus_never_stops_a_decision(self):
        """The decision is the security-relevant part. The event is reporting."""

        class BrokenBus:
            def emit(self, *args, **kwargs):
                raise RuntimeError("the bus is broken")

        class RecordingTerminal:
            async def ask(self, tool, tier, detail):
                return True

        composite = CompositeApprovalPrompt(
            terminal=RecordingTerminal(),
            publish=lambda *_: (_ for _ in ()).throw(RuntimeError("broken")),
        )
        gate = PermissionGate(composite, bus=BrokenBus())
        decision = await gate.check(
            a_call(), a_tool(PermissionTier.SENSITIVE), detail="C:/a.txt"
        )
        assert decision.decision is Decision.APPROVED


class TestTheHudServer:
    """The server: loopback only, token required, one approval path."""

    async def _serve(self, **kwargs):
        bus = EventBus()
        approval = HudApprovalPrompt(
            lambda type_, data, request_id: bus.emit(
                type_, data, request_id=request_id
            )
        )
        # A panel with a browser attached is the healthy case. The server
        # sets this itself when a stream connects; here the test stands in
        # for the browser.
        approval.set_healthy(True)
        context = HudContext(bus=bus, approval=approval, **kwargs)
        server = HudServer(context, port=0)
        await server.start()
        return server, bus, approval

    async def _get(self, server, path, token=None):
        headers = {}
        if token:
            headers[TOKEN_HEADER] = token
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.port}{path}", headers=headers
        )
        # The client is blocking, so it runs on a thread: the server shares
        # this event loop and must keep running while the request is made.
        def fetch():
            with urllib.request.urlopen(request, timeout=5.0) as response:
                return json.loads(response.read().decode("utf-8"))

        return await asyncio.to_thread(fetch)

    async def test_a_request_without_a_token_is_refused(self):
        server, _, _ = await self._serve()
        try:
            with pytest.raises(urllib.error.HTTPError) as caught:
                await self._get(server, "/api/snapshot")
            assert caught.value.code == 403
        finally:
            await server.stop()

    async def test_a_request_with_the_wrong_token_is_refused(self):
        server, _, _ = await self._serve()
        try:
            with pytest.raises(urllib.error.HTTPError) as caught:
                await self._get(server, "/api/snapshot", token="not-the-token")
            assert caught.value.code == 403
        finally:
            await server.stop()

    async def test_a_request_with_the_token_is_answered(self):
        server, _, _ = await self._serve()
        try:
            payload = await self._get(server, "/api/snapshot", token=server.token)
            assert payload["ok"] is True
            assert "health" in payload["data"]
        finally:
            await server.stop()

    async def test_the_health_is_the_core_health(self):
        server, _, _ = await self._serve()
        try:
            payload = await self._get(server, "/api/health", token=server.token)
            assert payload["data"]["core"] == "up"
        finally:
            await server.stop()

    async def test_an_answer_can_only_be_approved_or_denied(self):
        """The endpoint cannot express anything else."""
        server, _, _ = await self._serve()
        try:
            body = json.dumps({"decision": "maybe"}).encode("utf-8")
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.port}/api/permissions/p-1/answer",
                data=body,
                headers={TOKEN_HEADER: server.token, "Content-Type": "application/json"},
                method="POST",
            )
            with pytest.raises(urllib.error.HTTPError) as caught:
                await asyncio.to_thread(
                    urllib.request.urlopen, request, timeout=5.0
                )
            assert caught.value.code == 400
        finally:
            await server.stop()

    async def test_answering_an_unknown_prompt_is_a_conflict(self):
        """A late answer cannot reopen a decision."""
        server, _, _ = await self._serve()
        try:
            body = json.dumps({"decision": "approved"}).encode("utf-8")
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.port}/api/permissions/p-99/answer",
                data=body,
                headers={TOKEN_HEADER: server.token, "Content-Type": "application/json"},
                method="POST",
            )
            with pytest.raises(urllib.error.HTTPError) as caught:
                await asyncio.to_thread(
                    urllib.request.urlopen, request, timeout=5.0
                )
            assert caught.value.code == 409
        finally:
            await server.stop()

    async def test_a_pending_prompt_is_visible_in_the_snapshot(self):
        server, _, approval = await self._serve()
        try:
            task = asyncio.create_task(
                approval.ask_with_context(
                    "files.write",
                    PermissionTier.CRITICAL,
                    "C:/a.txt",
                    {"path": "a.txt"},
                    "r-1",
                )
            )
            await asyncio.sleep(0.05)
            payload = await self._get(server, "/api/snapshot", token=server.token)
            pending = payload["data"]["permissions"]["pending"]
            assert len(pending) == 1
            assert pending[0]["detail"] == "C:/a.txt"
            assert pending[0]["tier"] == "critical"
            approval.deny_all()
            await task
        finally:
            await server.stop()

    async def test_the_server_binds_to_loopback(self):
        """Never a wildcard address: the API must not reach the network."""
        server, _, _ = await self._serve()
        try:
            assert server._host == "127.0.0.1"
        finally:
            await server.stop()

    async def test_a_filter_in_the_query_string_reaches_the_handler(self):
        """A filter that never arrives is a filter that silently does nothing.

        A GET has no body, so its parameters live in the query string. The
        trace view asks for one request's calls with `?request_id=...`; if
        the server drops the parameter, the client receives every call
        instead of the one it asked for.
        """
        log = ProviderCallLog()
        log.record("r-1", model="m", messages=[Message(role=Role.USER, content="a")])
        log.record("r-2", model="m", messages=[Message(role=Role.USER, content="b")])
        server, _, _ = await self._serve(provider_calls=log)
        try:
            payload = await self._get(
                server,
                "/api/providers/calls?request_id=r-2",
                token=server.token,
            )
            assert [call["request_id"] for call in payload["data"]] == ["r-2"]
        finally:
            await server.stop()

    async def test_the_audit_filter_in_the_query_string_reaches_the_handler(self):
        """The same rule applies to every filtered GET, not just one."""
        audit = AuditLog()
        audit.record(
            PermissionDecision(
                tool="files.write",
                tier=PermissionTier.CRITICAL,
                decision=Decision.APPROVED,
            )
        )
        audit.record(
            PermissionDecision(
                tool="web.search",
                tier=PermissionTier.ROUTINE,
                decision=Decision.AUTO,
            )
        )
        server, _, _ = await self._serve(audit=audit)
        try:
            payload = await self._get(
                server, "/api/audit?tool=files.write", token=server.token
            )
            assert [entry["tool"] for entry in payload["data"]] == ["files.write"]
        finally:
            await server.stop()


class _FakeEngine:
    """The slice of the conversation engine the HUD server touches."""

    def __init__(self) -> None:
        self.history: list[Message] = []

    def turn_messages(self, request_id: str) -> list[Message]:
        """The messages of one request, oldest first."""
        return [m for m in self.history if m.request_id == request_id]


class _FakeIntelligence:
    """A stand-in for the intelligence layer.

    It follows the same contract as the real one: it emits `text.delta`
    on the bus *itself* while it streams, and it appends the finished
    turn to the engine's history. The HUD server must do neither.
    """

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self.engine = _FakeEngine()

    async def stream(self, request):
        self._bus.emit("request.started", {}, request_id=request.request_id)
        self.engine.history.append(
            Message(
                role=Role.USER,
                content=request.text,
                request_id=request.request_id,
            )
        )
        self._bus.emit("text.delta", {"delta": "hello"}, request_id=request.request_id)
        yield "hello"
        self.engine.history.append(
            Message(
                role=Role.ASSISTANT,
                content="hello",
                request_id=request.request_id,
            )
        )
        self._bus.emit("request.finished", {}, request_id=request.request_id)


class TestTheHudServerHardening:
    """The fixes that keep the HUD safe and correct.

    Three of them are the same defect wearing different clothes: a route
    that trusts something it should check — the `Host` header, the token,
    or the shape of a stored message.
    """

    async def _serve(self, **kwargs):
        bus = EventBus()
        context = HudContext(bus=bus, **kwargs)
        server = HudServer(context, port=0)
        await server.start()
        return server, bus

    async def _raw(self, port: int, request: str) -> str:
        """Send a request over a raw socket, so the headers are exactly
        what this test says they are."""
        def send():
            with socket.create_connection(("127.0.0.1", port), timeout=5.0) as sock:
                sock.sendall(request.encode("latin-1"))
                chunks = []
                while True:
                    data = sock.recv(4096)
                    if not data:
                        break
                    chunks.append(data)
                    if b"\r\n\r\n" in b"".join(chunks) and b"Content-Length" in b"".join(chunks):
                        break
                return b"".join(chunks).decode("latin-1")

        return await asyncio.to_thread(send)

    # -- the token ----------------------------------------------------------

    async def test_the_page_loads_without_a_token(self, tmp_path):
        """The browser cannot tag a page navigation with a header.

        The bundle is the app and nothing more: it holds no data and
        grants no power, so it is served without a token. Everything it
        reads is behind the token.
        """
        bundle = tmp_path / "dist"
        bundle.mkdir()
        (bundle / "index.html").write_text("<html>casper</html>", encoding="utf-8")
        server, _ = await self._serve(bundle_dir=bundle)
        try:
            response = await self._raw(
                server.port,
                f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{server.port}\r\n"
                "Connection: close\r\n\r\n",
            )
            assert response.startswith("HTTP/1.1 200 OK")
            assert "casper" in response
        finally:
            await server.stop()

    async def test_the_api_still_refuses_a_request_without_a_token(self, tmp_path):
        """The page is open; the data behind it is not free."""
        bundle = tmp_path / "dist"
        bundle.mkdir()
        (bundle / "index.html").write_text("<html>casper</html>", encoding="utf-8")
        server, _ = await self._serve(bundle_dir=bundle)
        try:
            response = await self._raw(
                server.port,
                f"GET /api/snapshot HTTP/1.1\r\nHost: 127.0.0.1:{server.port}\r\n"
                "Connection: close\r\n\r\n",
            )
            assert response.startswith("HTTP/1.1 403 Forbidden")
        finally:
            await server.stop()

    async def test_the_api_answers_with_the_token(self, tmp_path):
        bundle = tmp_path / "dist"
        bundle.mkdir()
        (bundle / "index.html").write_text("<html>casper</html>", encoding="utf-8")
        server, _ = await self._serve(bundle_dir=bundle)
        try:
            response = await self._raw(
                server.port,
                f"GET /api/snapshot HTTP/1.1\r\nHost: 127.0.0.1:{server.port}\r\n"
                f"x-casper-token: {server.token}\r\nConnection: close\r\n\r\n",
            )
            assert response.startswith("HTTP/1.1 200 OK")
        finally:
            await server.stop()

    # -- the host header ----------------------------------------------------

    @pytest.mark.parametrize(
        "host",
        [
            "127.0.0.1",
            "127.0.0.1:8765",
            "localhost",
            "localhost:8765",
            "LOCALHOST:8765",
            "[::1]",
            "[::1]:8765",
        ],
    )
    def test_a_loopback_host_is_accepted(self, host):
        server = HudServer(HudContext(bus=EventBus()), port=0)
        assert server._check_host(host) is True

    @pytest.mark.parametrize(
        "host",
        [
            "",
            "evil.example.com",
            "attacker.com:8765",
            "127.0.0.1.evil.com",
            "127.0.0.1.evil.com:8765",
            "0.0.0.0",
            "192.168.1.5",
            "example.com:8765",
            # A prefix of a loopback name is not a loopback name.
            "127.0.0.1:80@evil.com",
            "127.0.0.1:8765@evil.com",
            "localhost:80@evil.com",
            "[::1]evil.com",
            "[::1]:80@evil.com",
            "[::1",
            "127.0.0.1:not-a-port",
            "127.0.0.1:",
        ],
    )
    def test_a_foreign_host_is_refused(self, host):
        """The refusal cases, not just the accepted ones.

        A check that only ever sees `127.0.0.1:8765` cannot fail.
        """
        server = HudServer(HudContext(bus=EventBus()), port=0)
        assert server._check_host(host) is False

    async def test_a_foreign_host_is_refused_over_the_wire(self):
        """The check is wired into the request path, not just present."""
        server, _ = await self._serve()
        try:
            response = await self._raw(
                server.port,
                f"GET /api/snapshot HTTP/1.1\r\nHost: 127.0.0.1:80@evil.com\r\n"
                f"x-casper-token: {server.token}\r\nConnection: close\r\n\r\n",
            )
            assert response.startswith("HTTP/1.1 403 Forbidden")
        finally:
            await server.stop()

    async def test_the_localhost_name_is_accepted_over_the_wire(self):
        """The owner may type `localhost` instead of the address."""
        server, _ = await self._serve()
        try:
            response = await self._raw(
                server.port,
                f"GET /api/snapshot HTTP/1.1\r\nHost: localhost:{server.port}\r\n"
                f"x-casper-token: {server.token}\r\nConnection: close\r\n\r\n",
            )
            assert response.startswith("HTTP/1.1 200 OK")
        finally:
            await server.stop()

    # -- the stored message -------------------------------------------------

    async def test_the_snapshot_answers_when_a_conversation_has_messages(
        self, tmp_path
    ):
        """A stored message has no id of its own; the server must not
        invent one, and must not read a field that does not exist."""
        manager = ConversationManager(SQLiteConversationStore(tmp_path / "c.db"))
        record = manager.start(source="text", title="a chat")
        manager.record_turn(
            [
                Message(role=Role.USER, content="hello"),
                Message(role=Role.ASSISTANT, content="hi there"),
            ],
            request_id="r-9",
        )
        server, _ = await self._serve(conversations=manager)
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.port}/api/snapshot",
                headers={TOKEN_HEADER: server.token},
            )

            def fetch():
                with urllib.request.urlopen(request, timeout=5.0) as response:
                    return json.loads(response.read().decode("utf-8"))

            payload = await asyncio.to_thread(fetch)
            assert payload["ok"] is True
            messages = payload["data"]["conversation"]["messages"]
            assert len(messages) == 2
            assert messages[0]["id"] == f"{record.conversation_id}:0"
            assert messages[0]["role"] == "user"
            assert messages[0]["content"] == "hello"
            assert messages[0]["request_id"] == "r-9"
        finally:
            await server.stop()

    async def test_a_turn_without_a_request_id_is_reported_as_null(self, tmp_path):
        """A turn that was never part of a request has no id to report.

        The field is null rather than an invented value, so a surface can
        tell a restored turn from one it watched live.
        """
        manager = ConversationManager(SQLiteConversationStore(tmp_path / "c.db"))
        manager.start(source="text", title="a chat")
        manager.record_turn([Message(role=Role.USER, content="hello")])
        server, _ = await self._serve(conversations=manager)
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.port}/api/snapshot",
                headers={TOKEN_HEADER: server.token},
            )

            def fetch():
                with urllib.request.urlopen(request, timeout=5.0) as response:
                    return json.loads(response.read().decode("utf-8"))

            payload = await asyncio.to_thread(fetch)
            messages = payload["data"]["conversation"]["messages"]
            assert messages[0]["request_id"] is None
        finally:
            await server.stop()

    # -- the events ---------------------------------------------------------

    async def test_a_fragment_is_published_once(self):
        """The intelligence owns `text.delta`.

        The server used to publish the same fragment again while it
        drained the stream, and the HUD rendered every word twice.
        """
        bus = EventBus()
        queue = bus.subscribe()
        intelligence = _FakeIntelligence(bus)
        server, _ = await self._serve(intelligence=intelligence)
        try:
            await server._run_request(
                Request(text="hello", request_id="r-1")
            )
        finally:
            await server.stop()

        deltas = []
        while not queue.empty():
            event = queue.get_nowait()
            if event.type == "text.delta":
                deltas.append(event.data["delta"])
        assert deltas == ["hello"]

    async def test_every_core_event_arrives_once(self):
        """The server adds no events of its own to a request.

        `request.started`, `text.delta` and `request.finished` belong to
        the intelligence layer. A surface that announces them a second
        time makes the HUD render the answer twice and end the stream
        before the answer arrives.
        """
        bus = EventBus()
        queue = bus.subscribe()
        intelligence = _FakeIntelligence(bus)
        server, _ = await self._serve(intelligence=intelligence)
        try:
            await server._run_request(
                Request(text="hello", request_id="r-1")
            )
        finally:
            await server.stop()

        seen = []
        while not queue.empty():
            seen.append(queue.get_nowait().type)
        assert seen == ["request.started", "text.delta", "request.finished"]

    async def test_a_browser_turn_is_recorded(self, tmp_path):
        """A turn typed in the browser belongs to a conversation.

        Without this the exchange would float free of the transcript, and
        the owner would lose it.
        """
        manager = ConversationManager(SQLiteConversationStore(tmp_path / "c.db"))
        bus = EventBus()
        intelligence = _FakeIntelligence(bus)
        server, _ = await self._serve(
            conversations=manager, intelligence=intelligence
        )
        try:
            body = json.dumps({"text": "hello"}).encode("utf-8")
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.port}/api/chat",
                data=body,
                headers={TOKEN_HEADER: server.token, "Content-Type": "application/json"},
                method="POST",
            )

            def fetch():
                with urllib.request.urlopen(request, timeout=5.0) as response:
                    return json.loads(response.read().decode("utf-8"))

            payload = await asyncio.to_thread(fetch)
            assert payload["ok"] is True
            conversation_id = payload["data"]["conversation_id"]
            assert conversation_id

            # The task runs in the background: wait for the turn to land.
            for _ in range(100):
                if manager.messages(conversation_id):
                    break
                await asyncio.sleep(0.02)

            messages = manager.messages(conversation_id)
            assert [m.content for m in messages] == ["hello", "hello"]
            assert [m.role for m in messages] == ["user", "assistant"]
            # The turn is stored with the request id, so the HUD can tell
            # that the turn it kept locally is the turn the snapshot holds.
            assert [m.request_id for m in messages] == [
                payload["data"]["request_id"],
                payload["data"]["request_id"],
            ]
        finally:
            await server.stop()

    async def test_an_overlapping_terminal_turn_is_not_recorded_twice(self, tmp_path):
        """Two surfaces turning at once must not double the transcript.

        The terminal and the HUD share one conversation engine. When a
        browser turn arrives while a terminal turn is in flight, the
        browser's turn must not pick up the terminal's messages — and the
        terminal's turn must not be written twice.

        The turn is found by its request id, not by a slice of the shared
        history.
        """
        manager = ConversationManager(SQLiteConversationStore(tmp_path / "c.db"))
        bus = EventBus()
        intelligence = _FakeIntelligence(bus)
        server, _ = await self._serve(
            conversations=manager, intelligence=intelligence
        )
        try:
            # A terminal turn is in flight: its user message is committed,
            # its answer is not yet.
            intelligence.engine.history.append(
                Message(role=Role.USER, content="typed question", request_id="r-term")
            )

            await server._run_request(Request(text="browser question", request_id="r-hud"))

            # The terminal's turn is recorded too, and it holds only its
            # own messages.
            manager.record_turn(
                intelligence.engine.turn_messages("r-term"), request_id="r-term"
            )

            messages = manager.messages()
            # Three messages, no duplicates, each under its own request id.
            assert sorted((m.content, m.request_id) for m in messages) == sorted(
                [
                    ("typed question", "r-term"),
                    ("browser question", "r-hud"),
                    ("hello", "r-hud"),
                ]
            )
        finally:
            await server.stop()


class TestTheConcurrentAgentTurns:
    """Two agent turns at once must not tangle.

    The terminal and the HUD talk to the same engine and the same
    orchestrator. When a browser turn arrives while a terminal turn is in
    flight, neither turn may pick up the other's messages, and neither may
    spend the other's run budget.
    """

    @staticmethod
    def _provider(tool_calls: int = 1):
        """A provider that asks for a tool and then answers from it.

        `tool_calls` is how many times it asks for the tool before it
        answers. More than one is how the run budget is tested.
        """
        from casper.providers.base import Capability
        from casper.providers.events import EventKind, ProviderEvent, ToolCallRequest

        class _Provider:
            name = "scripted"

            async def complete_events(self, messages, *, model=None, tools=()):
                # The last question starts this turn; everything before it
                # belongs to an earlier turn.
                last_question = max(
                    index
                    for index, message in enumerate(messages)
                    if getattr(message, "role", "") == Role.USER
                )
                # Every turn is the same, so both turns can run at once.
                # The tool calls come first; the answer comes once the
                # model has seen as many tool results as it asked for.
                # Only the tool messages of *this* turn are counted: the
                # conversation holds the other turn's tool messages too,
                # but those sit before this turn's question, so they are
                # skipped.
                asked = sum(
                    1
                    for message in messages[last_question + 1 :]
                    if getattr(message, "role", "") == Role.TOOL
                )
                if asked >= tool_calls:
                    yield ProviderEvent(kind=EventKind.TEXT, text="done")
                    return
                yield ProviderEvent(
                    kind=EventKind.TOOL_CALL,
                    tool_call=ToolCallRequest(
                        call_id=f"c-{asked}",
                        name="files-read",
                        arguments={"path": "a.py"},
                    ),
                )

            async def capabilities(self):
                return frozenset({Capability.STREAMING, Capability.TOOLS})

            async def models(self):
                from casper.providers.base import ModelInfo

                return [ModelInfo(id="test/model")]

            async def health(self):
                from casper.core.lifecycle import Health

                return Health.UP

        return _Provider()

    @staticmethod
    def _intelligence(tmp_path, provider, *, max_tool_calls: int = 8):
        """An intelligence on the agent path."""
        from casper.agents.definition import AgentDefinition
        from casper.agents.registry import AgentRegistry
        from casper.agents.selection import AgentSelector
        from casper.conversation.engine import ConversationEngine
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
        from casper.orchestration.limits import RunLimits
        from casper.permissions.gate import PermissionGate
        from casper.tools.executor import ToolExecutor
        from casper.tools.registry import ToolRegistry

        tools = ToolRegistry()
        tools.register(
            ToolDefinition(
                name="files-read",
                description="reads a file",
                parameters={"type": "object"},
                tier=PermissionTier.SAFE,
                handler=lambda arguments, scope: "the file says hello",
            )
        )
        orchestrator = Orchestrator(
            provider=provider,
            tools=tools,
            gate=PermissionGate(),
            executor=ToolExecutor(tools, scopes={"project": tmp_path}),
            limits=RunLimits(max_tool_calls=max_tool_calls),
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
        agents = AgentRegistry()
        agents.register(
            AgentDefinition(
                name="reader",
                description="reads files",
                tools=("files-read",),
                is_default=True,
            )
        )
        engine = ConversationEngine(provider)
        return CentralIntelligence(
            engine,
            ModelRouter(registry, RoutingConfig(default="test/model")),
            orchestrator=orchestrator,
            selector=AgentSelector(agents),
        )

    async def test_two_overlapping_turns_do_not_duplicate_the_question(
        self, tmp_path
    ):
        """Each turn is committed once, with its own messages.

        The agent path used to commit a *slice* of the shared history, so
        a second turn arriving during the first re-committed the first
        turn's messages: the owner's question appeared twice.
        """
        from casper.core.models import Request

        intelligence = self._intelligence(tmp_path, self._provider())
        engine = intelligence.engine

        async def turn(question: str, request_id: str) -> None:
            request = Request(text=question, request_id=request_id)
            async for _ in intelligence.stream(request):
                pass

        await asyncio.gather(
            turn("from the HUD", "r-hud"),
            turn("from the terminal", "r-term"),
        )

        # Each turn is in the history exactly once: one question, the tool
        # call, and the answer.
        for request_id, question in (
            ("r-hud", "from the HUD"),
            ("r-term", "from the terminal"),
        ):
            messages = engine.turn_messages(request_id)
            assert [m.role for m in messages] == [Role.USER, Role.TOOL, Role.ASSISTANT], (
                f"turn {request_id} holds {len(messages)} messages"
            )
            assert messages[0].content == question
            assert messages[-1].content == "done"

    async def test_two_overlapping_turns_each_get_a_full_run_budget(
        self, tmp_path
    ):
        """Neither turn is cut short by the other's spending.

        The limits used to be one shared instance that each run reset, so
        one turn's reset wiped the other's count and both turns spent one
        budget between them.

        Each turn asks for two tool calls and is allowed two. A shared
        budget of two would let the first turn through and stop the
        second — or stop both, depending on the order. Per-run limits let
        each turn make both of its calls.
        """
        from casper.core.models import Request

        intelligence = self._intelligence(
            tmp_path, self._provider(tool_calls=2), max_tool_calls=2
        )
        engine = intelligence.engine

        async def turn(question: str, request_id: str) -> None:
            request = Request(text=question, request_id=request_id)
            async for _ in intelligence.stream(request):
                pass

        await asyncio.gather(
            turn("from the HUD", "r-hud"),
            turn("from the terminal", "r-term"),
        )

        # Each turn made its two tool calls and got its answer: the
        # question, two tool messages, and the answer.
        for request_id in ("r-hud", "r-term"):
            messages = engine.turn_messages(request_id)
            assert [m.role for m in messages] == [
                Role.USER,
                Role.TOOL,
                Role.TOOL,
                Role.ASSISTANT,
            ], f"turn {request_id} holds {len(messages)} messages"
            assert messages[-1].content == "done"
