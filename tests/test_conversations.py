"""Tests for the conversation subsystem.

The four things this milestone has to prove:

* a conversation survives a restart (persistence);
* two conversations never mix (isolation);
* the messages come back in the order they were said (ordering);
* everything that worked before still works (regression).

The store is exercised against a real SQLite file in a temporary directory,
not a mock, because the properties above are properties of the *storage*.
"""

from __future__ import annotations

import pytest

from casper.conversation.engine import ConversationEngine
from casper.conversations import (
    ConversationManager,
    ConversationRecord,
    SQLiteConversationStore,
    StoredMessage,
)
from casper.conversations.export import to_markdown, to_plain_text
from casper.core.errors import StorageError
from casper.core.models import Message, Role


@pytest.fixture
def store(tmp_path):
    """A conversation store on a real SQLite file."""
    store = SQLiteConversationStore(tmp_path / "conversations.db")
    yield store
    store.close()


@pytest.fixture
def manager(store):
    """A manager over that store."""
    return ConversationManager(store)


def say(text: str, role: Role = Role.USER) -> Message:
    """One message."""
    return Message(role=role, content=text)


class TestStore:
    """The storage contract."""

    def test_a_conversation_round_trips(self, store):
        record = ConversationRecord(title="First", source="text")
        store.add_conversation(record)

        loaded = store.get_conversation(record.conversation_id)

        assert loaded is not None
        assert loaded.title == "First"
        assert loaded.source == "text"

    def test_an_unknown_conversation_is_none(self, store):
        assert store.get_conversation("nope") is None

    def test_a_duplicate_conversation_id_is_refused(self, store):
        record = ConversationRecord()
        store.add_conversation(record)

        with pytest.raises(StorageError):
            store.add_conversation(record)

    def test_conversations_are_listed_newest_first(self, store):
        older = ConversationRecord(title="older", source="text")
        newer = ConversationRecord(title="newer", source="text")
        store.add_conversation(older)
        store.add_conversation(newer)

        listed = store.list_conversations()

        assert [record.conversation_id for record in listed][0] == newer.conversation_id

    def test_messages_are_stored_in_order(self, store):
        record = ConversationRecord()
        store.add_conversation(record)
        for text in ("first", "second", "third"):
            store.add_message(StoredMessage(record.conversation_id, text))

        messages = store.messages(record.conversation_id)

        assert [m.content for m in messages] == ["first", "second", "third"]
        assert [m.sequence for m in messages] == [0, 1, 2]

    def test_deleting_a_conversation_removes_its_messages(self, store):
        record = ConversationRecord()
        store.add_conversation(record)
        store.add_message(StoredMessage(record.conversation_id, "hello"))

        store.delete_conversation(record.conversation_id)

        assert store.get_conversation(record.conversation_id) is None
        assert store.messages(record.conversation_id) == []

    def test_clearing_keeps_the_conversation(self, store):
        record = ConversationRecord()
        store.add_conversation(record)
        store.add_message(StoredMessage(record.conversation_id, "hello"))

        removed = store.clear_messages(record.conversation_id)

        assert removed == 1
        assert store.get_conversation(record.conversation_id) is not None
        assert store.messages(record.conversation_id) == []

    def test_a_tool_message_keeps_its_tool_call_id(self, store):
        """The OpenAI protocol pairs a tool result with the request that made it.

        A restored conversation that loses the pairing carries an orphaned
        tool message on the next request.
        """
        store.add_conversation(
            ConversationRecord(conversation_id="c1", title="t", source="text")
        )
        store.add_message(
            StoredMessage(
                conversation_id="c1",
                content="read_file(path) -> ok",
                role=Role.TOOL.value,
                tool_call_id="call_1",
            )
        )
        restored = store.messages("c1")[0]
        assert restored.tool_call_id == "call_1"
        assert restored.to_message().tool_call_id == "call_1"

    def test_an_ordinary_message_has_no_tool_call_id(self, store):
        store.add_conversation(
            ConversationRecord(conversation_id="c1", title="t", source="text")
        )
        store.add_message(
            StoredMessage(conversation_id="c1", content="hello", role=Role.USER.value)
        )
        assert store.messages("c1")[0].tool_call_id == ""

    def test_a_store_written_before_the_column_gains_it(self, tmp_path):
        """An existing store is migrated, not abandoned."""
        import sqlite3

        path = tmp_path / "conversations.db"
        connection = sqlite3.connect(path)
        connection.executescript(
            """
            CREATE TABLE conversations (
                conversation_id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL,
                started_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE messages (
                conversation_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (conversation_id, sequence)
            );
            """
        )
        connection.execute(
            "INSERT INTO messages VALUES ('c1', 0, 'user', 'hello', '2026-01-01T00:00:00')"
        )
        connection.commit()
        connection.close()

        store = SQLiteConversationStore(path)
        try:
            messages = store.messages("c1")
            assert messages[0].content == "hello"
            assert messages[0].tool_call_id == ""
        finally:
            store.close()

    def test_a_corrupt_store_starts_empty_and_keeps_the_file(self, tmp_path):
        path = tmp_path / "conversations.db"
        path.write_bytes(b"this is not a database")

        store = SQLiteConversationStore(path)
        try:
            assert store.list_conversations() == []
        finally:
            store.close()
        assert (tmp_path / "conversations.db.corrupt").exists()


class TestPersistence:
    """A conversation must survive a restart."""

    def test_a_conversation_survives_a_restart(self, tmp_path):
        path = tmp_path / "conversations.db"

        first = SQLiteConversationStore(path)
        manager = ConversationManager(first)
        manager.start(title="a conversation")
        manager.record_turn([say("hello"), say("hi there", Role.ASSISTANT)])
        first.close()

        second = SQLiteConversationStore(path)
        try:
            reopened = ConversationManager(second)
            resumed = reopened.resume()

            assert resumed is not None
            assert resumed.title == "a conversation"
            assert [m.content for m in reopened.messages()] == ["hello", "hi there"]
        finally:
            second.close()

    def test_a_restart_resumes_the_most_recent_conversation(self, tmp_path):
        path = tmp_path / "conversations.db"

        first = SQLiteConversationStore(path)
        manager = ConversationManager(first)
        manager.start(title="older")
        manager.record_turn([say("in the older one")])
        first.close()

        # A second, later conversation.
        second = SQLiteConversationStore(path)
        manager2 = ConversationManager(second)
        manager2.start(title="newer")
        manager2.record_turn([say("in the newer one")])
        second.close()

        third = SQLiteConversationStore(path)
        try:
            resumed = ConversationManager(third).resume()
            assert resumed is not None
            assert resumed.title == "newer"
        finally:
            third.close()

    def test_the_turn_is_recorded_only_when_it_completes(self, manager):
        """A failed request leaves no half-written transcript."""
        manager.start()
        # Nothing is recorded until `record_turn` is called, which the CLI
        # does only after the answer has finished.
        assert manager.messages() == []

    def test_an_empty_turn_is_not_recorded(self, manager):
        manager.start()
        manager.record_turn([say("   ")])
        assert manager.messages() == []


class TestIsolation:
    """Two conversations must never mix."""

    def test_each_conversation_keeps_its_own_messages(self, manager):
        first = manager.start(title="first")
        manager.record_turn([say("in the first"), say("answer one", Role.ASSISTANT)])

        second = manager.start(title="second")
        manager.record_turn([say("in the second"), say("answer two", Role.ASSISTANT)])

        first_messages = manager.messages(first.conversation_id)
        second_messages = manager.messages(second.conversation_id)
        assert [m.content for m in first_messages] == ["in the first", "answer one"]
        assert [m.content for m in second_messages] == ["in the second", "answer two"]

    def test_the_sequences_are_independent(self, manager):
        first = manager.start()
        manager.record_turn([say("one"), say("two")])
        second = manager.start()
        manager.record_turn([say("three")])

        assert [m.sequence for m in manager.messages(first.conversation_id)] == [0, 1]
        assert [m.sequence for m in manager.messages(second.conversation_id)] == [0]

    def test_switching_makes_the_other_conversation_active(self, manager):
        first = manager.start(title="first")
        manager.record_turn([say("in the first")])
        second = manager.start(title="second")
        manager.record_turn([say("in the second")])

        manager.switch_to(first.conversation_id)

        assert manager.active_id == first.conversation_id
        assert [m.content for m in manager.messages()] == ["in the first"]

    def test_switching_to_an_unknown_conversation_is_refused(self, manager):
        with pytest.raises(StorageError):
            manager.switch_to("nosuchid")

    def test_deleting_the_active_conversation_leaves_no_active_one(self, manager):
        record = manager.start()
        manager.delete(record.conversation_id)
        assert manager.active_id is None


class TestOrdering:
    """Messages must come back in the order they were said."""

    def test_a_long_conversation_keeps_its_order(self, manager):
        manager.start()
        expected = [f"message {number}" for number in range(20)]
        for text in expected:
            manager.record_turn([say(text)])

        assert [m.content for m in manager.messages()] == expected

    def test_a_user_and_its_answer_stay_adjacent(self, manager):
        manager.start()
        manager.record_turn([say("question one"), say("answer one", Role.ASSISTANT)])
        manager.record_turn([say("question two"), say("answer two", Role.ASSISTANT)])

        contents = [m.content for m in manager.messages()]
        assert contents == [
            "question one",
            "answer one",
            "question two",
            "answer two",
        ]

    def test_clearing_then_talking_restarts_the_sequence(self, manager):
        manager.start()
        manager.record_turn([say("before")])
        manager.clear()
        manager.record_turn([say("after")])

        messages = manager.messages()
        assert [m.content for m in messages] == ["after"]
        # The old messages are gone, so the sequence starts again at zero.
        assert messages[0].sequence == 0


class TestSwitchingInTheEngine:
    """The engine's history is replaced, never appended to."""

    def test_replace_history_swaps_the_conversation(self):
        class FakeProvider:
            name = "fake"

            def complete(self, messages, *, model=None):
                async def gen():
                    yield "ok"

                return gen()

        engine = ConversationEngine(FakeProvider())
        engine.replace_history([say("from the other conversation")])

        assert [m.content for m in engine.history] == ["from the other conversation"]

    def test_two_conversations_never_interleave_in_the_context(self):
        class FakeProvider:
            name = "fake"

            def complete(self, messages, *, model=None):
                async def gen():
                    yield "ok"

                return gen()

        manager = ConversationManager(SQLiteConversationStore(":memory:"))
        first = manager.start(title="first")
        manager.record_turn([say("in the first")])
        second = manager.start(title="second")
        manager.record_turn([say("in the second")])

        engine = ConversationEngine(FakeProvider())
        engine.replace_history(manager.history(first.conversation_id))
        contents = [m.content for m in engine.context("a question")]
        assert "in the first" in contents
        assert "in the second" not in contents

        engine.replace_history(manager.history(second.conversation_id))
        contents = [m.content for m in engine.context("a question")]
        assert "in the second" in contents
        assert "in the first" not in contents


class TestSearch:
    """Finding a conversation by what was said."""

    def test_a_conversation_is_found_by_its_title(self, manager):
        record = manager.start(title="the router milestone")
        manager.record_turn([say("something")])

        matches = manager.search("router")

        assert [match.record.conversation_id for match in matches] == [
            record.conversation_id
        ]

    def test_a_conversation_is_found_by_what_was_said(self, manager):
        record = manager.start(title="untitled")
        manager.record_turn([say("the gateway runs on port 20128")])

        matches = manager.search("gateway")

        assert [match.record.conversation_id for match in matches] == [
            record.conversation_id
        ]

    def test_a_conversation_with_no_match_is_not_returned(self, manager):
        manager.start(title="something else")
        manager.record_turn([say("unrelated words")])

        assert manager.search("kubernetes") == []

    def test_an_empty_query_matches_nothing(self, manager):
        manager.start(title="anything")
        assert manager.search("") == []

    def test_the_match_says_why_it_matched(self, manager):
        manager.start(title="the router milestone")
        manager.record_turn([say("something")])

        matches = manager.search("router")

        assert "router" in matches[0].reason()


class TestExport:
    """Plain-text export."""

    def test_a_conversation_exports_as_markdown(self, manager):
        record = manager.start(title="the router milestone")
        manager.record_turn([say("hello"), say("hi there", Role.ASSISTANT)])

        exported = manager.export(record.conversation_id)

        assert "# the router milestone" in exported
        assert "hello" in exported
        assert "hi there" in exported
        assert record.conversation_id in exported

    def test_a_conversation_exports_as_plain_text(self, manager):
        record = manager.start(title="a conversation")
        manager.record_turn([say("hello")])

        exported = manager.export(record.conversation_id, fmt="text")

        assert "# " not in exported
        assert "hello" in exported

    def test_exporting_the_active_conversation_needs_no_id(self, manager):
        manager.start(title="a conversation")
        manager.record_turn([say("hello")])

        assert "hello" in manager.export()

    def test_exporting_with_no_conversation_is_refused(self, manager):
        with pytest.raises(StorageError):
            manager.export()

    def test_exporting_an_unknown_conversation_is_refused(self, manager):
        with pytest.raises(StorageError):
            manager.export("nosuchid")

    def test_the_markdown_export_labels_the_speaker(self, manager):
        record = manager.start()
        manager.record_turn([say("the question"), say("the answer", Role.ASSISTANT)])

        exported = to_markdown(record, manager.messages(record.conversation_id))

        assert "You" in exported
        assert "CASPER" in exported

    def test_the_plain_text_export_labels_the_speaker(self, manager):
        record = manager.start()
        manager.record_turn([say("the question"), say("the answer", Role.ASSISTANT)])

        exported = to_plain_text(record, manager.messages(record.conversation_id))

        assert "You:" in exported
        assert "CASPER:" in exported


class TestTitles:
    """The title is derived from the first thing said."""

    def test_the_first_question_becomes_the_title(self, manager):
        manager.start()
        manager.record_turn([say("what is the router")])

        assert manager.active is not None
        assert manager.active.title == "what is the router"

    def test_a_long_first_message_is_truncated(self, manager):
        manager.start()
        manager.record_turn([say("x" * 200)])

        assert manager.active is not None
        assert len(manager.active.title) <= 60
        assert manager.active.title.endswith("…")

    def test_the_title_can_be_renamed(self, manager):
        record = manager.start()
        manager.record_turn([say("something")])

        renamed = manager.rename(record.conversation_id, "my own title")

        assert renamed.title == "my own title"

    def test_renaming_an_unknown_conversation_is_refused(self, manager):
        with pytest.raises(StorageError):
            manager.rename("nosuchid", "a title")


class TestSeparationFromMemory:
    """The conversation store and the memory store are separate."""

    def test_the_transcript_is_not_written_to_the_memory_store(self, tmp_path):
        from casper.memory.sqlite_store import SQLiteMemoryStore

        conversation_store = SQLiteConversationStore(tmp_path / "conversations.db")
        memory_store = SQLiteMemoryStore(tmp_path / "memory.db")
        try:
            manager = ConversationManager(conversation_store)
            manager.start()
            manager.record_turn([say("I prefer Rust")])

            assert len(memory_store.all()) == 0
        finally:
            conversation_store.close()
            memory_store.close()

    def test_a_memory_is_not_written_into_the_transcript(self, tmp_path):
        from casper.memory.service import MemoryManager
        from casper.memory.sqlite_store import SQLiteMemoryStore

        conversation_store = SQLiteConversationStore(tmp_path / "conversations.db")
        memory_store = SQLiteMemoryStore(tmp_path / "memory.db")
        try:
            manager = ConversationManager(conversation_store)
            manager.start()
            manager.record_turn([say("hello")])
            MemoryManager(memory_store).remember("I prefer Rust")

            contents = [m.content for m in manager.messages()]
            assert contents == ["hello"]
        finally:
            conversation_store.close()
            memory_store.close()

    def test_the_two_stores_are_separate_files(self, tmp_path):
        from casper.memory.sqlite_store import SQLiteMemoryStore

        conversation_store = SQLiteConversationStore(tmp_path / "conversations.db")
        memory_store = SQLiteMemoryStore(tmp_path / "memory.db")
        try:
            assert conversation_store.path != memory_store.path
        finally:
            conversation_store.close()
            memory_store.close()
