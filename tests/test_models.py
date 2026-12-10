"""Core domain types."""

from __future__ import annotations

import pytest

from casper.core.models import (
    Conversation,
    Decision,
    MemoryItem,
    MemoryKind,
    Message,
    PermissionDecision,
    PermissionTier,
    Request,
    Response,
    Role,
    Source,
    ToolCall,
    ToolResult,
    Turn,
)


class TestRequest:
    def test_empty_text_is_rejected(self):
        with pytest.raises(ValueError, match="must not be empty"):
            Request(text="   ")

    def test_default_request_id_is_unique(self):
        assert Request(text="a").request_id != Request(text="a").request_id

    def test_source_defaults_to_text(self):
        assert Request(text="a").source is Source.TEXT


class TestResponse:
    def test_links_to_the_request(self):
        request = Request(text="hello")
        response = Response(text="hi", request_id=request.request_id)
        assert response.request_id == request.request_id

    def test_fallback_defaults_to_false(self):
        assert Response(text="hi", request_id="x").fallback_used is False


class TestTurnAndConversation:
    def test_turn_pairs_request_with_response(self):
        request = Request(text="hello")
        turn = Turn(request=request, response=Response(text="hi", request_id=request.request_id))
        assert turn.response.text == "hi"

    def test_conversation_preserves_order(self):
        conversation = Conversation()
        for text in ("one", "two", "three"):
            request = Request(text=text)
            conversation.add(
                Turn(request=request, response=Response(text=text.upper(), request_id=request.request_id))
            )
        assert [t.request.text for t in conversation.turns] == ["one", "two", "three"]


class TestPermissionDecision:
    def test_auto_is_allowed(self):
        decision = PermissionDecision(tool="read_file", tier=PermissionTier.SAFE, decision=Decision.AUTO)
        assert decision.allowed is True

    def test_approved_is_allowed(self):
        decision = PermissionDecision(
            tool="read_file", tier=PermissionTier.SENSITIVE, decision=Decision.APPROVED
        )
        assert decision.allowed is True

    def test_denied_is_not_allowed(self):
        decision = PermissionDecision(
            tool="delete_file", tier=PermissionTier.CRITICAL, decision=Decision.DENIED
        )
        assert decision.allowed is False

    def test_timed_out_is_not_allowed(self):
        decision = PermissionDecision(
            tool="delete_file", tier=PermissionTier.CRITICAL, decision=Decision.TIMED_OUT
        )
        assert decision.allowed is False


class TestToolTypes:
    def test_tool_result_carries_error(self):
        result = ToolResult(call_id="1", success=False, error="permission denied")
        assert result.success is False
        assert result.error == "permission denied"

    def test_tool_call_carries_agent(self):
        call = ToolCall(call_id="1", name="read_file", arguments={"path": "a"}, agent="developer")
        assert call.agent == "developer"


class TestMemoryItem:
    def test_requires_content(self):
        item = MemoryItem(content="Prefers British English", kind=MemoryKind.PREFERENCE)
        assert item.scope == "user"
        assert item.reason is None
