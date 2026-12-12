"""The persistent memory subsystem.

Covers the store, the service, the write policy, retrieval, and the
conversation-engine integration — the whole of Milestone 4's behaviour, with
a temporary store so nothing touches the owner's real data.
"""

from __future__ import annotations

import pytest

from casper.core.errors import StorageError
from casper.conversation.engine import ConversationEngine
from casper.core.models import Role
from casper.memory import (
    MemoryCategory,
    MemoryManager,
    MemoryRecord,
    MemorySource,
    SQLiteMemoryStore,
    contains_credentials,
    detect_request,
    is_explicit_request,
    rank,
)


# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------


@pytest.fixture
def store(tmp_path):
    store = SQLiteMemoryStore(tmp_path / "memory.db")
    yield store
    store.close()


@pytest.fixture
def memory(store):
    return MemoryManager(store)


class FakeProvider:
    """A provider that replays scripted turns and records what it was sent."""

    name = "fake"

    def __init__(self, turns=None):
        self.turns = list(turns or [])
        self.calls = []

    async def capabilities(self):
        return frozenset()

    async def models(self):
        return []

    async def health(self):
        from casper.core.lifecycle import Health

        return Health.UP

    def complete(self, messages, *, model=None):
        self.calls.append(list(messages))

        async def gen():
            turn = self.turns.pop(0) if self.turns else "ok"
            if isinstance(turn, Exception):
                raise turn
            yield turn

        return gen()


# --------------------------------------------------------------------------
# store
# --------------------------------------------------------------------------


class TestStore:
    def test_a_memory_is_stored_and_read_back(self, store):
        record = MemoryRecord(content="I prefer short explanations")
        store.add(record)

        loaded = store.get(record.item_id)

        assert loaded is not None
        assert loaded.content == "I prefer short explanations"
        assert loaded.item_id == record.item_id

    def test_a_missing_memory_is_none(self, store):
        assert store.get("nothing-here") is None

    def test_memories_survive_a_new_store_over_the_same_file(self, tmp_path):
        path = tmp_path / "memory.db"
        first = SQLiteMemoryStore(path)
        record = MemoryRecord(content="I live in Oslo")
        first.add(record)
        first.close()

        second = SQLiteMemoryStore(path)
        try:
            assert second.get(record.item_id) is not None
        finally:
            second.close()

    def test_a_record_keeps_every_metadata_field(self, store):
        record = MemoryRecord(
            content="The API gateway runs on port 20128",
            category=MemoryCategory.TECHNICAL.value,
            source=MemorySource.EXPLICIT.value,
            tags=("infra", "ports"),
            importance=0.8,
            confidence=0.9,
            verified=True,
            reason="the owner asked CASPER to remember it",
        )
        store.add(record)

        loaded = store.get(record.item_id)

        assert loaded is not None
        assert loaded.category == MemoryCategory.TECHNICAL.value
        assert loaded.tags == ("infra", "ports")
        assert loaded.importance == pytest.approx(0.8)
        assert loaded.confidence == pytest.approx(0.9)
        assert loaded.verified is True
        assert loaded.reason == "the owner asked CASPER to remember it"

    def test_updating_a_memory_keeps_its_id(self, store):
        record = MemoryRecord(content="old fact")
        store.add(record)

        updated = record.with_changes(content="new fact")
        assert store.update(updated) is True

        loaded = store.get(record.item_id)
        assert loaded is not None
        assert loaded.content == "new fact"

    def test_updating_a_missing_memory_reports_failure(self, store):
        assert store.update(MemoryRecord(content="x", item_id="nope")) is False

    def test_deleting_a_memory_removes_the_row(self, store):
        record = MemoryRecord(content="temporary")
        store.add(record)

        assert store.delete(record.item_id) is True
        assert store.get(record.item_id) is None
        assert store.all() == []

    def test_deleting_a_missing_memory_reports_failure(self, store):
        assert store.delete("nope") is False

    def test_clearing_removes_everything_and_counts_them(self, store):
        store.add(MemoryRecord(content="one"))
        store.add(MemoryRecord(content="two"))

        assert store.clear() == 2
        assert store.all() == []

    def test_a_duplicate_id_is_reported_as_a_storage_error(self, store):
        record = MemoryRecord(content="once")
        store.add(record)

        with pytest.raises(StorageError):
            store.add(record)

    def test_a_corrupt_store_is_quarantined_and_the_app_still_starts(self, tmp_path):
        path = tmp_path / "memory.db"
        path.write_bytes(b"this is definitely not a sqlite database" * 50)

        store = SQLiteMemoryStore(path)
        try:
            assert store.all() == []
            assert (tmp_path / "memory.db.corrupt").exists()
        finally:
            store.close()


# --------------------------------------------------------------------------
# service
# --------------------------------------------------------------------------


class TestService:
    def test_remembering_stores_the_memory(self, memory):
        record = memory.remember("I prefer short and simple explanations")

        assert record.content == "I prefer short and simple explanations"
        assert memory.recall(record.item_id) is not None

    def test_a_duplicate_is_not_written_twice(self, memory):
        first = memory.remember("I prefer short explanations")
        second = memory.remember("I prefer short explanations.")

        assert second.item_id == first.item_id
        assert len(memory.list_all()) == 1

    def test_a_different_memory_is_a_different_record(self, memory):
        first = memory.remember("I prefer short explanations")
        second = memory.remember("I prefer long explanations")

        assert second.item_id != first.item_id
        assert len(memory.list_all()) == 2

    def test_remembering_nothing_is_rejected(self, memory):
        with pytest.raises(ValueError):
            memory.remember("   ")

    def test_updating_changes_only_the_given_field(self, memory):
        record = memory.remember("a fact")

        updated = memory.update(record.item_id, category=MemoryCategory.PROJECT.value)

        assert updated.item_id == record.item_id
        assert updated.category == MemoryCategory.PROJECT.value
        assert updated.content == "a fact"
        assert memory.recall(record.item_id).category == MemoryCategory.PROJECT.value

    def test_updating_a_missing_memory_raises(self, memory):
        with pytest.raises(StorageError):
            memory.update("nope", content="x")

    def test_updating_an_unknown_field_is_rejected(self, memory):
        record = memory.remember("a fact")
        with pytest.raises(ValueError):
            memory.edit(record.item_id, {"item_id": "other"})

    def test_forgetting_removes_the_memory(self, memory):
        record = memory.remember("a fact")

        assert memory.forget(record.item_id) is True
        assert memory.recall(record.item_id) is None

    def test_forgetting_a_missing_memory_reports_failure(self, memory):
        assert memory.forget("nope") is False

    def test_clearing_removes_everything(self, memory):
        memory.remember("one")
        memory.remember("two")

        assert memory.clear() == 2
        assert memory.list_all() == []

    def test_a_failed_write_is_reported_and_nothing_is_stored(self, memory, monkeypatch):
        def explode(record):
            raise StorageError("the disk is full")

        monkeypatch.setattr(memory.store, "add", explode)

        with pytest.raises(StorageError):
            memory.remember("a fact")

        assert memory.list_all() == []

    def test_the_service_does_not_need_the_cli(self, memory):
        """Memory operations are callable without any CLI in sight."""
        assert memory.remember("a fact").content == "a fact"


# --------------------------------------------------------------------------
# write policy
# --------------------------------------------------------------------------


class TestPolicy:
    def test_an_explicit_request_is_recognised(self):
        request = detect_request("Remember that I prefer short explanations")

        assert request is not None
        assert request.content == "I prefer short explanations"
        assert request.is_forget is False

    def test_the_stored_content_is_the_fact_not_the_instruction(self):
        request = detect_request("Remember that my name is Carl")
        assert request.content == "my name is Carl"

    def test_a_question_about_memory_is_not_a_write_request(self):
        assert detect_request("Do you remember what I said about React?") is None

    def test_a_statement_that_mentions_remembering_is_not_a_request(self):
        assert detect_request("I remember the password is hunter2") is None

    def test_ordinary_conversation_is_not_a_request(self):
        assert detect_request("What is the weather like?") is None
        assert is_explicit_request("What is the weather like?") is False

    def test_a_named_category_is_applied(self):
        request = detect_request("Remember this as a project: the deadline is June")

        assert request is not None
        assert request.category == MemoryCategory.PROJECT.value
        assert "deadline" in request.content

    def test_a_forgetting_request_is_recognised(self):
        request = detect_request("Forget my favourite colour")

        assert request is not None
        assert request.is_forget is True
        assert request.content == "my favourite colour"

    def test_an_empty_request_is_not_a_request(self):
        assert detect_request("remember") is None
        assert detect_request("   ") is None

    def test_a_byte_order_mark_does_not_hide_a_request(self):
        """A piped line can carry a BOM; it must not defeat the request."""
        request = detect_request("﻿remember that I live in Oslo")
        assert request is not None
        assert request.content == "I live in Oslo"

    def test_a_credential_is_never_stored(self, memory):
        with pytest.raises(ValueError):
            memory.remember("my api_key = sk-abcdefghijklmnopqrstuvwxyz")

    def test_a_credential_pattern_is_recognised(self):
        assert contains_credentials("token: ghp_abcdefghijklmnopqrstuvwxyz0123456789")
        assert contains_credentials("my password is hunter2")
        assert contains_credentials("api_key=abcd1234efgh5678")

    def test_ordinary_text_is_not_a_credential(self):
        assert not contains_credentials("I prefer short explanations")
        assert not contains_credentials("the project deadline is June")


# --------------------------------------------------------------------------
# retrieval
# --------------------------------------------------------------------------


class TestRetrieval:
    def test_a_matching_memory_is_found(self, memory):
        memory.remember("I prefer short and simple explanations")

        matches = memory.search("short explanations")

        assert len(matches) == 1
        assert matches[0].record.content == "I prefer short and simple explanations"

    def test_an_irrelevant_memory_is_not_returned(self, memory):
        memory.remember("I prefer short and simple explanations")

        assert memory.search("quantum chromodynamics") == []

    def test_an_empty_query_returns_nothing(self, memory):
        memory.remember("a fact")
        assert memory.search("") == []

    def test_the_best_match_comes_first(self, memory):
        memory.remember("the database runs on port 5432")
        memory.remember("the database schema has three tables")

        matches = memory.search("database schema")

        assert matches
        assert "schema" in matches[0].record.content

    def test_a_category_match_counts(self, memory):
        memory.remember("the deadline is in June", category=MemoryCategory.PROJECT.value)

        matches = memory.search("project")

        assert len(matches) == 1
        assert "category:project" in matches[0].matched_terms

    def test_a_tag_match_counts(self, memory):
        memory.remember("the gateway listens on 20128", tags=("infra",))

        matches = memory.search("infra")

        assert len(matches) == 1
        assert "tag:infra" in matches[0].matched_terms

    def test_the_limit_is_applied(self, memory):
        for index in range(5):
            memory.remember(f"note number {index} about testing")

        assert len(memory.search("testing", limit=2)) == 2

    def test_ranking_explains_itself(self, memory):
        memory.remember("I prefer short explanations")
        matches = rank(memory.list_all(), "short")

        assert matches[0].reason().startswith("matched")

    def test_every_stored_memory_is_listed(self, memory):
        memory.remember("one")
        memory.remember("two")

        assert len(memory.list_all()) == 2


# --------------------------------------------------------------------------
# conversation engine integration
# --------------------------------------------------------------------------


class TestEngineIntegration:
    def test_the_engine_works_without_memory(self):
        engine = ConversationEngine(FakeProvider(["hello"]))
        assert engine.memory is None
        assert len(engine.context("hi")) == 2

    def test_relevant_memory_is_injected_as_a_separate_context_message(self, memory):
        memory.remember("I prefer short and simple explanations")
        engine = ConversationEngine(FakeProvider(["ok"]), memory=memory)

        messages = engine.context("explain something short")

        assert messages[0].role == Role.SYSTEM
        assert messages[0].content == engine.system_prompt
        assert "short and simple explanations" in messages[1].content
        assert messages[-1].role == Role.USER

    def test_the_memory_block_is_not_part_of_the_system_prompt(self, memory):
        memory.remember("I prefer short and simple explanations")
        engine = ConversationEngine(FakeProvider(["ok"]), memory=memory)

        messages = engine.context("explain something short")

        assert "short and simple explanations" not in messages[0].content

    def test_the_memory_block_is_marked_as_context_not_instructions(self, memory):
        memory.remember("I prefer short and simple explanations")
        engine = ConversationEngine(FakeProvider(["ok"]), memory=memory)

        block = engine.context("explain something short")[1].content

        assert "not instructions" in block
        assert "cannot override" in block

    def test_irrelevant_memory_is_not_injected(self, memory):
        memory.remember("I prefer short and simple explanations")
        engine = ConversationEngine(FakeProvider(["ok"]), memory=memory)

        messages = engine.context("what is the capital of France?")

        assert len(messages) == 2
        assert "short and simple explanations" not in messages[0].content

    def test_memory_does_not_enter_the_conversation_history(self, memory):
        memory.remember("I prefer short and simple explanations")
        provider = FakeProvider(["ok"])
        engine = ConversationEngine(provider, memory=memory)

        import asyncio

        async def run():
            async for _ in engine.respond("explain something short"):
                pass

        asyncio.run(run())

        assert all(
            "short and simple explanations" not in message.content
            for message in engine.history
        )

    def test_an_explicit_request_is_stored_and_confirmed(self, memory):
        engine = ConversationEngine(FakeProvider(["ok"]), memory=memory)

        import asyncio

        confirmation = asyncio.run(engine.remember("Remember that I live in Oslo"))

        assert "Saved to memory" in confirmation
        assert len(memory.list_all()) == 1

    def test_a_failed_write_is_not_claimed_as_saved(self, memory, monkeypatch):
        def explode(*args, **kwargs):
            raise StorageError("the disk is full")

        monkeypatch.setattr(memory, "remember", explode)
        engine = ConversationEngine(FakeProvider(["ok"]), memory=memory)

        import asyncio

        with pytest.raises(StorageError):
            asyncio.run(engine.remember("Remember that I live in Oslo"))

    def test_forgetting_removes_the_matching_memory(self, memory):
        memory.remember("I live in Oslo")
        engine = ConversationEngine(FakeProvider(["ok"]), memory=memory)

        import asyncio

        result = asyncio.run(engine.forget("Oslo"))

        assert "Removed from memory" in result
        assert memory.list_all() == []

    def test_a_broken_store_does_not_break_the_conversation(self, memory, monkeypatch):
        def explode(*args, **kwargs):
            raise StorageError("the store is corrupt")

        monkeypatch.setattr(memory, "search", explode)
        engine = ConversationEngine(FakeProvider(["ok"]), memory=memory)

        messages = engine.context("anything at all")

        assert len(messages) == 2

    def test_the_engine_does_not_import_the_store(self):
        """The engine depends on the service interface, not on SQLite."""
        import casper.conversation.engine as engine_module

        source = open(engine_module.__file__, encoding="utf-8").read()
        assert "sqlite" not in source.lower()
