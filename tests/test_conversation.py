"""The conversation engine.

The engine's job is state: what is in the context, what gets recorded, and —
above all — what does *not* get recorded when a request fails.
"""

from __future__ import annotations

import pytest

from casper.core.errors import AuthError, RateLimitedError, UnavailableError
from casper.core.models import Role
from casper.conversation import ConversationEngine, SYSTEM_PROMPT


class FakeProvider:
    """A provider that replays scripted turns and records what it was sent.

    Each entry in `turns` is one call: a string is answered, an exception is
    raised. Every answer is streamed in two pieces, so the tests can see that
    the deltas arrive rather than the whole answer at once.
    """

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
            midpoint = max(1, len(turn) // 2)
            yield turn[:midpoint]
            yield turn[midpoint:]

        return gen()


def make_engine(**kwargs):
    provider = kwargs.pop("provider", None) or FakeProvider(["hello there"])
    engine = ConversationEngine(provider, **kwargs)
    return engine, provider


async def drain(engine, text):
    """Run a turn to completion and return the streamed answer."""
    return "".join([delta async for delta in engine.respond(text)])


class TestFirstMessage:
    async def test_answers_the_first_message(self):
        engine, _ = make_engine(provider=FakeProvider(["hello there"]))
        assert (await drain(engine, "hi")).strip() == "hello there"

    async def test_the_system_prompt_is_included(self):
        engine, provider = make_engine()
        await drain(engine, "hi")
        sent = provider.calls[0]
        assert sent[0].role is Role.SYSTEM
        assert sent[0].content == SYSTEM_PROMPT

    async def test_a_custom_system_prompt_is_used(self):
        engine, provider = make_engine(system_prompt="Be brief.")
        await drain(engine, "hi")
        assert provider.calls[0][0].content == "Be brief."

    async def test_the_user_message_is_last(self):
        engine, provider = make_engine()
        await drain(engine, "what is React?")
        assert provider.calls[0][-1].role is Role.USER
        assert provider.calls[0][-1].content == "what is React?"

    async def test_an_empty_message_is_refused(self):
        engine, provider = make_engine()
        with pytest.raises(ValueError):
            await drain(engine, "   ")
        assert provider.calls == []

    async def test_the_provider_is_asked_for_the_configured_model(self):
        engine, provider = make_engine(model="some/model")
        await drain(engine, "hi")
        assert engine._model == "some/model"


class TestSessionContext:
    async def test_a_second_message_keeps_the_first(self):
        engine, provider = make_engine(
            provider=FakeProvider(["React is a library", "Like a toolkit"])
        )
        await drain(engine, "What is React?")
        await drain(engine, "Explain that more simply.")

        second_call = provider.calls[1]
        contents = [m.content for m in second_call]
        assert "What is React?" in contents
        assert "React is a library" in contents
        assert contents[-1] == "Explain that more simply."

    async def test_message_order_is_preserved(self):
        engine, provider = make_engine(
            provider=FakeProvider(["one", "two", "three"])
        )
        await drain(engine, "first")
        await drain(engine, "second")
        await drain(engine, "third")

        contents = [m.content for m in provider.calls[-1]]
        assert contents == [
            SYSTEM_PROMPT,
            "first",
            "one",
            "second",
            "two",
            "third",
        ]

    async def test_roles_alternate_correctly(self):
        engine, provider = make_engine(
            provider=FakeProvider(["one", "two"])
        )
        await drain(engine, "first")
        await drain(engine, "second")

        # The request carries the system prompt, the first exchange, and the
        # new question; the answer to it is not in the request.
        roles = [m.role for m in provider.calls[-1]]
        assert roles == [
            Role.SYSTEM,
            Role.USER,
            Role.ASSISTANT,
            Role.USER,
        ]

    async def test_the_system_prompt_is_not_repeated_in_the_history(self):
        engine, provider = make_engine(
            provider=FakeProvider(["one", "two"])
        )
        await drain(engine, "first")
        await drain(engine, "second")

        # One system message per request, not one per turn in the history.
        assert sum(1 for m in provider.calls[-1] if m.role is Role.SYSTEM) == 1

    async def test_the_history_holds_the_turn(self):
        engine, _ = make_engine()
        await drain(engine, "hi")
        assert [(m.role, m.content) for m in engine.history] == [
            (Role.USER, "hi"),
            (Role.ASSISTANT, "hello there"),
        ]


class TestStreaming:
    async def test_deltas_are_yielded_as_they_arrive(self):
        engine, _ = make_engine(provider=FakeProvider(["one two three"]))
        deltas = [delta async for delta in engine.respond("hi")]
        assert len(deltas) == 2
        assert "".join(deltas) == "one two three"

    async def test_the_answer_is_recorded_once_the_stream_completes(self):
        engine, _ = make_engine(provider=FakeProvider(["complete answer"]))
        await drain(engine, "hi")
        assert engine.history[-1].content == "complete answer"


class TestFailures:
    async def test_a_failed_request_records_nothing(self):
        engine, _ = make_engine(
            provider=FakeProvider([UnavailableError("gateway down")])
        )
        with pytest.raises(UnavailableError):
            await drain(engine, "hi")
        assert engine.history == []

    async def test_the_conversation_survives_a_failure(self):
        engine, provider = make_engine(
            provider=FakeProvider(["first answer", RateLimitedError("too fast")])
        )
        await drain(engine, "first")
        with pytest.raises(RateLimitedError):
            await drain(engine, "second")

        assert [m.content for m in engine.history] == ["first", "first answer"]

    async def test_the_next_turn_after_a_failure_still_has_the_earlier_context(self):
        engine, provider = make_engine(
            provider=FakeProvider(
                ["first answer", AuthError("nope"), "second answer"]
            )
        )
        await drain(engine, "first")
        with pytest.raises(AuthError):
            await drain(engine, "second")
        await drain(engine, "third")

        contents = [m.content for m in provider.calls[-1]]
        assert contents == [
            SYSTEM_PROMPT,
            "first",
            "first answer",
            "third",
        ]

    async def test_a_failed_turn_does_not_leave_a_lone_user_message(self):
        """The history never holds a question without its answer."""
        engine, _ = make_engine(
            provider=FakeProvider([UnavailableError("down")])
        )
        with pytest.raises(UnavailableError):
            await drain(engine, "orphan question")
        assert engine.history == []

    async def test_an_empty_answer_is_not_recorded(self):
        engine, _ = make_engine(provider=FakeProvider(["   "]))
        with pytest.raises(Exception) as exc:
            await drain(engine, "hi")
        assert "empty answer" in str(exc.value)
        assert engine.history == []

    async def test_a_partial_stream_is_not_recorded(self):
        """A stream that breaks mid-way leaves the conversation untouched."""
        engine = ConversationEngine(BreakingProvider())
        with pytest.raises(UnavailableError):
            await drain(engine, "hi")
        assert engine.history == []


class BreakingProvider:
    """A provider that fails after producing some text."""

    name = "breaking"

    async def capabilities(self):
        return frozenset()

    async def models(self):
        return []

    async def health(self):
        from casper.core.lifecycle import Health

        return Health.UP

    def complete(self, messages, *, model=None):
        async def gen():
            yield "half an "
            raise UnavailableError("connection lost")

        return gen()


class TestClearing:
    async def test_clear_empties_the_history(self):
        engine, _ = make_engine()
        await drain(engine, "hi")
        engine.clear()
        assert engine.history == []

    async def test_clear_keeps_the_system_prompt(self):
        engine, _ = make_engine()
        engine.clear()
        assert engine.system_prompt == SYSTEM_PROMPT

    async def test_after_clearing_the_next_request_starts_fresh(self):
        engine, provider = make_engine(
            provider=FakeProvider(["first", "second"])
        )
        await drain(engine, "before")
        engine.clear()
        await drain(engine, "after")

        contents = [m.content for m in provider.calls[-1]]
        assert contents == [SYSTEM_PROMPT, "after"]


class TestSystemPrompt:
    def test_the_prompt_states_caspers_identity(self):
        assert "CASPER" in SYSTEM_PROMPT

    def test_the_prompt_carries_the_personality(self):
        for trait in ("Calm", "Loyal", "Professional", "Approachable"):
            assert trait in SYSTEM_PROMPT

    def test_the_prompt_does_not_claim_unimplemented_capabilities(self):
        """The prompt must not promise voice or a shell — neither exists."""
        assert "no voice" in SYSTEM_PROMPT
        assert "no shell" in SYSTEM_PROMPT

    def test_the_prompt_does_not_deny_the_capabilities_casper_has(self):
        """Stage 4: the stale denials are gone.

        CASPER can search the web, fetch pages, write files and read the
        machine's processes and status. A prompt that denies those is a
        false claim to the model.
        """
        assert "no web access" not in SYSTEM_PROMPT
        assert "no ability to change anything on the machine" not in SYSTEM_PROMPT
        assert "search the web" in SYSTEM_PROMPT
        assert "fetch pages" in SYSTEM_PROMPT
        assert "write files" in SYSTEM_PROMPT
        assert "list running processes" in SYSTEM_PROMPT
        assert "system status" in SYSTEM_PROMPT

    def test_the_prompt_states_the_capabilities_that_do_exist(self):
        """Milestone 7 gives CASPER a tool; the prompt must say so."""
        assert "read text files inside the project directory" in SYSTEM_PROMPT
        assert "no tools" not in SYSTEM_PROMPT

    def test_the_prompt_describes_memory_as_a_real_capability(self):
        """Memory exists now, so the prompt must not deny it."""
        assert "no memory between sessions" not in SYSTEM_PROMPT
        assert "remember information" in SYSTEM_PROMPT
