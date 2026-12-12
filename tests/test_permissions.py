"""The permission gate: the four tiers, and the rules that must never break.

The gate is the only path to a side effect, so these tests are mostly about
what it refuses: a timeout is a denial, a critical action is never
auto-approved by a stored preference, and a tool with no way to ask is not
run.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from casper.core.logging import MASK, clear_secrets, register_secret
from casper.core.models import Decision, PermissionDecision, PermissionTier, ToolCall
from casper.permissions.audit import AuditLog
from casper.permissions.gate import PermissionGate
from casper.tools.definition import ToolDefinition


def call(name: str = "delete_file", arguments: dict | None = None) -> ToolCall:
    return ToolCall(
        call_id="call_1",
        name=name,
        arguments=arguments or {"path": "a.txt"},
        agent="developer",
    )


def tool(tier: PermissionTier, name: str = "delete_file") -> ToolDefinition:
    return ToolDefinition(name=name, tier=tier)


class ScriptedPrompt:
    """A prompt that answers with a fixed script, and records what it was asked."""

    def __init__(self, answers: list[bool]) -> None:
        self.answers = list(answers)
        self.asked: list[tuple[str, PermissionTier, str]] = []

    async def ask(self, tool: str, tier: PermissionTier, detail: str) -> bool:
        self.asked.append((tool, tier, detail))
        if not self.answers:
            return False
        return self.answers.pop(0)


class TestTiers:
    async def test_a_safe_tool_is_auto_approved(self):
        gate = PermissionGate()
        decision = await gate.check(call(), tool(PermissionTier.SAFE))
        assert decision.decision is Decision.AUTO
        assert decision.allowed

    async def test_a_safe_tool_never_asks(self):
        prompt = ScriptedPrompt([True])
        gate = PermissionGate(prompt)
        await gate.check(call(), tool(PermissionTier.SAFE))
        assert prompt.asked == []

    async def test_a_routine_tool_is_auto_approved(self):
        gate = PermissionGate()
        decision = await gate.check(call(), tool(PermissionTier.ROUTINE))
        assert decision.decision is Decision.AUTO

    async def test_a_sensitive_tool_asks(self):
        prompt = ScriptedPrompt([True])
        gate = PermissionGate(prompt)
        decision = await gate.check(call(), tool(PermissionTier.SENSITIVE))
        assert decision.decision is Decision.APPROVED
        assert prompt.asked

    async def test_a_sensitive_tool_the_owner_refuses_is_denied(self):
        gate = PermissionGate(ScriptedPrompt([False]))
        decision = await gate.check(call(), tool(PermissionTier.SENSITIVE))
        assert decision.decision is Decision.DENIED
        assert not decision.allowed

    async def test_a_critical_tool_asks(self):
        prompt = ScriptedPrompt([True])
        gate = PermissionGate(prompt)
        decision = await gate.check(call(), tool(PermissionTier.CRITICAL))
        assert decision.decision is Decision.APPROVED
        assert prompt.asked

    async def test_a_critical_tool_names_the_exact_target(self):
        prompt = ScriptedPrompt([True])
        gate = PermissionGate(prompt)
        await gate.check(
            call(), tool(PermissionTier.CRITICAL), detail="the file C:/a.txt"
        )
        assert prompt.asked[0][2] == "the file C:/a.txt"

    async def test_the_tier_reaches_the_prompt(self):
        prompt = ScriptedPrompt([True])
        gate = PermissionGate(prompt)
        await gate.check(call(), tool(PermissionTier.SENSITIVE))
        assert prompt.asked[0][1] is PermissionTier.SENSITIVE


class TestTheRulesThatMustNotBreak:
    async def test_a_critical_action_ignores_a_stored_yes(self):
        """A preference saved earlier must never auto-approve a critical action."""
        prompt = ScriptedPrompt([True])
        gate = PermissionGate(prompt)
        gate.set_preference("delete_file", True)
        decision = await gate.check(call(), tool(PermissionTier.CRITICAL))
        assert decision.decision is Decision.APPROVED
        assert prompt.asked, "the critical tier must still ask"
        assert decision.reason == "you said yes"

    async def test_a_critical_action_ignores_a_stored_no_by_asking_anyway(self):
        prompt = ScriptedPrompt([True])
        gate = PermissionGate(prompt)
        gate.set_preference("delete_file", False)
        decision = await gate.check(call(), tool(PermissionTier.CRITICAL))
        assert prompt.asked, "the critical tier must always ask"
        assert decision.decision is Decision.APPROVED

    async def test_a_sensitive_tool_remembers_a_yes(self):
        prompt = ScriptedPrompt([True])
        gate = PermissionGate(prompt)
        gate.set_preference("delete_file", True)
        decision = await gate.check(call(), tool(PermissionTier.SENSITIVE))
        assert decision.decision is Decision.AUTO
        assert prompt.asked == []

    async def test_a_sensitive_tool_remembers_a_no(self):
        prompt = ScriptedPrompt([True])
        gate = PermissionGate(prompt)
        gate.set_preference("delete_file", False)
        decision = await gate.check(call(), tool(PermissionTier.SENSITIVE))
        assert decision.decision is Decision.DENIED
        assert prompt.asked == []

    async def test_a_timeout_is_a_denial(self):
        """A prompt that never answers must not become an approval."""

        class Silent:
            async def ask(self, tool, tier, detail):
                await asyncio.sleep(10)

        gate = PermissionGate(Silent(), timeout_seconds=0.01)
        decision = await gate.check(call(), tool(PermissionTier.SENSITIVE))
        assert decision.decision is Decision.TIMED_OUT
        assert not decision.allowed

    async def test_a_timeout_is_a_denial_for_the_critical_tier_too(self):
        class Silent:
            async def ask(self, tool, tier, detail):
                await asyncio.sleep(10)

        gate = PermissionGate(Silent(), timeout_seconds=0.01)
        decision = await gate.check(call(), tool(PermissionTier.CRITICAL))
        assert decision.decision is Decision.TIMED_OUT

    async def test_with_no_way_to_ask_the_tool_is_not_run(self):
        gate = PermissionGate()
        decision = await gate.check(call(), tool(PermissionTier.SENSITIVE))
        assert decision.decision is Decision.DENIED
        assert not decision.allowed

    async def test_a_broken_prompt_is_a_denial_not_an_approval(self):
        class Broken:
            async def ask(self, tool, tier, detail):
                raise RuntimeError("terminal gone")

        gate = PermissionGate(Broken())
        decision = await gate.check(call(), tool(PermissionTier.SENSITIVE))
        assert decision.decision is Decision.DENIED


class TestTheDecisionRecord:
    async def test_the_record_says_what_was_asked(self):
        gate = PermissionGate()
        decision = await gate.check(
            call(arguments={"path": "a.txt", "force": True}),
            tool(PermissionTier.SAFE),
        )
        assert decision.arguments == {"path": "a.txt", "force": True}

    async def test_the_record_says_who_asked(self):
        gate = PermissionGate()
        decision = await gate.check(call(), tool(PermissionTier.SAFE))
        assert decision.agent == "developer"

    async def test_the_record_says_which_tool(self):
        gate = PermissionGate()
        decision = await gate.check(call(), tool(PermissionTier.SAFE))
        assert decision.tool == "delete_file"
        assert decision.tier is PermissionTier.SAFE


class TestTheAuditLog:
    async def test_every_decision_is_recorded(self):
        audit = AuditLog()
        gate = PermissionGate(audit=audit)
        await gate.check(call(), tool(PermissionTier.SAFE))
        await gate.check(call(), tool(PermissionTier.SENSITIVE))
        assert len(audit.entries) == 2

    async def test_a_denied_decision_is_recorded_too(self):
        audit = AuditLog()
        gate = PermissionGate(ScriptedPrompt([False]), audit=audit)
        await gate.check(call(), tool(PermissionTier.SENSITIVE))
        assert audit.decisions() == [Decision.DENIED]

    async def test_the_record_carries_the_agent_and_the_arguments(self):
        audit = AuditLog()
        gate = PermissionGate(audit=audit)
        await gate.check(call(arguments={"path": "a.txt"}), tool(PermissionTier.SAFE))
        entry = audit.entries[0]
        assert entry.agent == "developer"
        assert entry.arguments == {"path": "a.txt"}

    def test_a_secret_in_the_arguments_is_masked(self):
        """The audit log must not become a place secrets are written down."""
        clear_secrets()
        register_secret("sk-supersecretvalue")
        try:
            audit = AuditLog()
            audit.record(
                PermissionDecision(
                    tool="t",
                    tier=PermissionTier.SAFE,
                    decision=Decision.AUTO,
                    arguments={"token": "sk-supersecretvalue", "path": "a.txt"},
                )
            )
            assert audit.entries[0].arguments["token"] == MASK
            written = json.dumps(audit.entries[0].to_dict())
            assert "sk-supersecretvalue" not in written
        finally:
            clear_secrets()

    def test_a_sensitive_key_is_masked_even_without_a_registered_secret(self):
        clear_secrets()
        try:
            audit = AuditLog()
            from casper.core.models import PermissionDecision

            audit.record(
                PermissionDecision(
                    tool="t",
                    tier=PermissionTier.SAFE,
                    decision=Decision.AUTO,
                    arguments={"password": "hunter2", "path": "a.txt"},
                )
            )
            assert audit.entries[0].arguments["password"] == MASK
            assert audit.entries[0].arguments["path"] == "a.txt"
        finally:
            clear_secrets()

    def test_the_decisions_are_written_as_json_lines(self, tmp_path):
        path = tmp_path / "audit.jsonl"
        audit = AuditLog(path=path)
        from casper.core.models import PermissionDecision

        audit.record(
            PermissionDecision(
                tool="read_file",
                tier=PermissionTier.SAFE,
                decision=Decision.AUTO,
                agent="general",
                arguments={"path": "a.txt"},
            )
        )
        lines = path.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 1
        assert json.loads(lines[0])["tool"] == "read_file"

    def test_the_summary_is_one_line_per_decision(self):
        audit = AuditLog()
        audit.record(
            PermissionDecision(
                tool="read_file", tier=PermissionTier.SAFE, decision=Decision.AUTO
            )
        )
        assert audit.summary().count("\n") == 0

    def test_an_empty_log_says_so(self):
        assert "No permission" in AuditLog().summary()

    def test_the_entries_can_be_filtered_by_tool(self):
        audit = AuditLog()
        audit.record(
            PermissionDecision(tool="a", tier=PermissionTier.SAFE, decision=Decision.AUTO)
        )
        audit.record(
            PermissionDecision(tool="b", tier=PermissionTier.SAFE, decision=Decision.AUTO)
        )
        assert len(audit.for_tool("a")) == 1
