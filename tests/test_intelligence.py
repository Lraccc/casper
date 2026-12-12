"""Central Intelligence, the Model Router, the Model Registry and the classifier.

These are the pieces that decide *which model answers*. The properties that
matter, and that the tests below pin down:

* a request is classified into a task category, and the choice is explainable;
* the router follows the configuration — override, then task assignment, then
  default — and never silently picks something it cannot vouch for;
* a capability nobody confirmed is never claimed;
* the Central Intelligence coordinates the existing subsystems and does not
  reimplement them.
"""

from __future__ import annotations

import pytest

from casper.conversation.engine import ConversationEngine
from casper.core.errors import ConfigError, ContextLimitError
from casper.core.models import Message, Request, Role
from casper.core.tokens import (
    estimate_message_tokens,
    estimate_text_tokens,
    estimate_tokens,
)
from casper.intelligence import (
    Availability,
    CapabilityConfidence,
    CentralIntelligence,
    Classification,
    ModelEntry,
    ModelRegistry,
    ModelRouter,
    RoutingConfig,
    TaskCategory,
    classify,
)
from casper.intelligence.classifier import DEFAULT_CATEGORY
from casper.providers.base import Capability


class FakeProvider:
    """A provider that replays scripted turns and records what it was sent."""

    name = "fake"

    def __init__(self, turns=None):
        self.turns = list(turns or [])
        self.calls = []
        #: The model each call asked for.
        self.asked_for = []
        #: The models the provider says it can serve.
        self.offered = []

    async def capabilities(self):
        return frozenset({Capability.STREAMING})

    async def models(self):
        from casper.providers.base import ModelInfo

        return [ModelInfo(id=model_id) for model_id in self.offered]

    async def health(self):
        from casper.core.lifecycle import Health

        return Health.UP

    def complete(self, messages, *, model=None):
        self.calls.append(list(messages))
        self.asked_for.append(model)

        async def gen():
            turn = self.turns.pop(0) if self.turns else "ok"
            if isinstance(turn, Exception):
                raise turn
            yield turn

        return gen()


def make_registry():
    """A registry with a general model and a coding model."""
    registry = ModelRegistry()
    registry.add(
        ModelEntry(
            id="vendor/general",
            provider="omniroute",
            display_name="General",
            categories=(TaskCategory.GENERAL.value,),
            streaming=True,
            availability=Availability.AVAILABLE,
            confidence=CapabilityConfidence.VERIFIED,
        )
    )
    registry.add(
        ModelEntry(
            id="vendor/coder",
            provider="omniroute",
            display_name="Coder",
            categories=(TaskCategory.CODING.value,),
            streaming=True,
            availability=Availability.AVAILABLE,
            confidence=CapabilityConfidence.VERIFIED,
        )
    )
    return registry


def make_router(**assignments):
    """A router whose default is `vendor/general`."""
    return ModelRouter(
        make_registry(),
        RoutingConfig(default="vendor/general", assignments=assignments),
    )


async def drain(intelligence, text):
    """Run a request to completion and return the answer."""
    return "".join([delta async for delta in intelligence.stream(Request(text=text))])


# --------------------------------------------------------------------------
# classifier
# --------------------------------------------------------------------------


class TestClassifier:
    def test_a_coding_request_is_classified_as_coding(self):
        result = classify("please write a function that sorts a list")
        assert result.category == TaskCategory.CODING.value
        assert result.matched_terms

    def test_a_writing_request_is_classified_as_writing(self):
        result = classify("draft an email to my manager")
        assert result.category == TaskCategory.WRITING.value

    def test_a_reasoning_request_is_classified_as_reasoning(self):
        result = classify("what are the trade-offs of this design?")
        assert result.category == TaskCategory.REASONING.value

    def test_a_research_request_is_classified_as_research(self):
        result = classify("research the sources on this topic")
        assert result.category == TaskCategory.RESEARCH.value

    def test_an_ordinary_request_is_general(self):
        result = classify("hello there")
        assert result.category == DEFAULT_CATEGORY
        assert result.confidence == "low"

    def test_a_byte_order_mark_does_not_hide_the_category(self):
        """A piped line can carry a BOM; it must not defeat the keywords."""
        result = classify("﻿write a function to parse json")
        assert result.category == TaskCategory.CODING.value

    def test_a_phrase_gives_high_confidence(self):
        result = classify("could you do a code review")
        assert result.confidence == "high"

    def test_the_reason_names_the_matched_terms(self):
        result = classify("debug this stack trace")
        assert "stack trace" in result.reason()

    def test_the_reason_of_a_general_request_says_so(self):
        result = classify("hello")
        assert "general" in result.reason()

    def test_a_new_category_needs_no_code_change(self):
        """The keyword table is the extension point."""
        from casper.intelligence import classifier as classifier_module

        original = classifier_module.CATEGORY_KEYWORDS["cooking"] = {
            "phrases": ("bake a cake",),
            "keywords": ("bake",),
        }
        try:
            result = classifier_module.classify("bake a cake")
            assert result.category == "cooking"
        finally:
            del classifier_module.CATEGORY_KEYWORDS["cooking"]
        assert original


# --------------------------------------------------------------------------
# registry
# --------------------------------------------------------------------------


class TestModelRegistry:
    def test_a_model_can_be_added(self):
        registry = ModelRegistry()
        registry.add(ModelEntry(id="a", provider="p"))
        assert registry.get("a") is not None
        assert len(registry) == 1

    def test_an_unknown_model_is_not_found(self):
        registry = ModelRegistry()
        assert registry.get("nope") is None

    def test_an_unknown_model_fails_loudly(self):
        registry = ModelRegistry()
        with pytest.raises(ConfigError) as excinfo:
            registry.require("nope")
        assert "nope" in str(excinfo.value)

    def test_metadata_can_be_updated(self):
        registry = ModelRegistry()
        registry.add(ModelEntry(id="a", provider="p"))
        registry.update("a", context_size=8000, notes="a note")
        entry = registry.get("a")
        assert entry.context_size == 8000
        assert entry.notes == "a note"

    def test_updating_an_unknown_model_fails_loudly(self):
        registry = ModelRegistry()
        with pytest.raises(ConfigError):
            registry.update("nope", context_size=8000)

    def test_a_model_can_be_removed(self):
        registry = ModelRegistry()
        registry.add(ModelEntry(id="a", provider="p"))
        assert registry.remove("a") is True
        assert registry.remove("a") is False

    def test_models_can_be_looked_up_by_category(self):
        registry = make_registry()
        found = registry.for_category(TaskCategory.CODING.value)
        assert [entry.id for entry in found] == ["vendor/coder"]

    def test_an_entry_needs_an_id(self):
        with pytest.raises(ValueError):
            ModelEntry(id="  ", provider="p")

    def test_an_entry_needs_a_provider(self):
        with pytest.raises(ValueError):
            ModelEntry(id="a", provider="")

    def test_a_context_window_must_be_positive(self):
        with pytest.raises(ValueError):
            ModelEntry(id="a", provider="p", context_size=0)

    def test_a_negative_cost_is_refused(self):
        with pytest.raises(ValueError):
            ModelEntry(id="a", provider="p", input_cost_per_mtok=-1.0)


class TestCapabilityClaims:
    """The registry never claims more than it knows."""

    def test_an_unknown_capability_is_not_claimed(self):
        entry = ModelEntry(id="a", provider="p", tools=None, vision=None)
        assert entry.supports(Capability.TOOLS) is False
        assert entry.supports(Capability.VISION) is False

    def test_a_configured_capability_is_not_verified_but_is_claimed(self):
        entry = ModelEntry(
            id="a",
            provider="p",
            tools=True,
            confidence=CapabilityConfidence.CONFIGURED,
        )
        assert entry.supports(Capability.TOOLS) is True
        assert entry.confidence is CapabilityConfidence.CONFIGURED

    def test_streaming_is_claimed_when_the_entry_says_so(self):
        assert ModelEntry(id="a", provider="p").supports(Capability.STREAMING)
        assert not ModelEntry(
            id="a", provider="p", streaming=False
        ).supports(Capability.STREAMING)

    def test_an_unavailable_model_is_not_available(self):
        entry = ModelEntry(
            id="a", provider="p", availability=Availability.UNAVAILABLE
        )
        assert entry.is_available() is False

    def test_an_unknown_availability_is_treated_as_available(self):
        entry = ModelEntry(id="a", provider="p", availability=Availability.UNKNOWN)
        assert entry.is_available() is True

    def test_the_summary_does_not_hide_unknown_capabilities(self):
        summary = ModelEntry(id="a", provider="p").summary()
        assert "tools=unknown" in summary
        assert "vision=unknown" in summary


# --------------------------------------------------------------------------
# router
# --------------------------------------------------------------------------


class TestModelRouter:
    def test_a_coding_request_goes_to_the_coding_model(self):
        router = make_router(coding="vendor/coder")
        selection = router.route(classify("write a function to parse json"))
        assert selection.model == "vendor/coder"
        assert selection.is_default is False

    def test_a_writing_request_uses_the_default_when_none_is_configured(self):
        router = make_router(coding="vendor/coder")
        selection = router.route(classify("draft an email to my manager"))
        assert selection.model == "vendor/general"
        assert selection.is_default is True

    def test_the_fallback_is_explained(self):
        router = make_router(coding="vendor/coder")
        selection = router.route(classify("draft an email to my manager"))
        assert "default" in selection.reason

    def test_an_explicit_override_wins(self):
        router = make_router(coding="vendor/coder")
        selection = router.route(
            classify("write a function to parse json"), override="vendor/general"
        )
        assert selection.model == "vendor/general"
        assert "you asked" in selection.reason

    def test_an_unknown_override_fails_loudly(self):
        router = make_router()
        with pytest.raises(ConfigError):
            router.route(classify("hello"), override="nope")

    def test_an_unavailable_override_fails_loudly(self):
        router = make_router()
        router.registry.update(
            "vendor/general", availability=Availability.UNAVAILABLE
        )
        with pytest.raises(ConfigError):
            router.route(classify("hello"), override="vendor/general")

    def test_an_unavailable_assigned_model_is_skipped(self):
        router = make_router(coding="vendor/coder")
        router.registry.update(
            "vendor/coder", availability=Availability.UNAVAILABLE
        )
        selection = router.route(classify("write a function to parse json"))
        assert selection.model == "vendor/general"
        assert selection.is_default is True

    def test_a_model_without_streaming_is_not_selected(self):
        router = make_router(coding="vendor/coder")
        router.registry.update("vendor/coder", streaming=False)
        selection = router.route(classify("write a function to parse json"))
        assert selection.model == "vendor/general"
        assert selection.is_default is True

    def test_an_unknown_configured_model_is_skipped(self):
        registry = ModelRegistry()
        router = ModelRouter(
            registry, RoutingConfig(default="vendor/general", assignments={"coding": "ghost"})
        )
        selection = router.route(classify("write a function to parse json"))
        # Nothing usable exists, so the default is used and said to be.
        assert selection.model == "vendor/general"
        assert selection.is_default is True

    def test_the_selection_carries_the_candidates(self):
        router = make_router(coding="vendor/coder")
        selection = router.route(classify("write a function to parse json"))
        assert "vendor/coder" in selection.candidates

    def test_no_fallback_chain_runs_after_a_failure(self):
        """D11: the router selects; it does not reroute a failed call."""
        router = make_router(coding="vendor/coder")
        selection = router.route(classify("write a function to parse json"))
        assert selection.model == "vendor/coder"
        # The candidates are carried for a future chain, but the selection
        # is a single model — there is nothing to walk.
        assert selection.model in selection.candidates

    def test_a_routing_config_needs_a_default(self):
        with pytest.raises(ConfigError):
            RoutingConfig(default="")

    def test_the_describe_lists_the_assignments(self):
        router = make_router(coding="vendor/coder")
        lines = router.describe()
        assert any("coding" in line for line in lines)
        assert any("vendor/general" in line for line in lines)

    def test_a_category_with_no_assignment_uses_the_default(self):
        config = RoutingConfig(default="vendor/general")
        assert config.model_for("cooking") == ("vendor/general", True)

    def test_a_category_with_an_assignment_uses_it(self):
        config = RoutingConfig(default="vendor/general", assignments={"coding": "vendor/coder"})
        assert config.model_for("coding") == ("vendor/coder", False)


# --------------------------------------------------------------------------
# central intelligence
# --------------------------------------------------------------------------


class TestCentralIntelligence:
    async def test_a_request_is_answered(self):
        provider = FakeProvider(["hello there"])
        engine = ConversationEngine(provider, model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router())

        assert (await drain(intelligence, "hi")).strip() == "hello there"

    async def test_the_routed_model_reaches_the_provider(self):
        provider = FakeProvider(["ok"])
        engine = ConversationEngine(provider, model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router(coding="vendor/coder"))

        await drain(intelligence, "write a function to parse json")

        assert provider.asked_for == ["vendor/coder"]

    async def test_the_execution_info_reports_the_routing(self):
        provider = FakeProvider(["ok"])
        engine = ConversationEngine(provider, model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router(coding="vendor/coder"))

        await drain(intelligence, "write a function to parse json")

        info = intelligence.last_info
        assert info.category == TaskCategory.CODING.value
        assert info.model == "vendor/coder"
        assert info.is_default_model is False
        assert info.routing_reason

    async def test_the_execution_info_counts_the_memories_used(self):
        from casper.memory.records import MemoryCategory, MemoryRecord
        from casper.memory.service import MemoryManager
        from casper.memory.store import MemoryStore

        class OneMemoryStore(MemoryStore):
            def __init__(self):
                self.records = [
                    MemoryRecord(
                        content="The owner prefers dark mode.",
                        category=MemoryCategory.PREFERENCE.value,
                        item_id="m1",
                    )
                ]

            def add(self, record):
                self.records.append(record)
                return record

            def get(self, item_id):
                return next((r for r in self.records if r.item_id == item_id), None)

            def all(self):
                return list(self.records)

            def update(self, record):
                return record

            def delete(self, item_id):
                return True

            def clear(self):
                count = len(self.records)
                self.records.clear()
                return count

        provider = FakeProvider(["ok"])
        engine = ConversationEngine(
            provider, model="vendor/general", memory=MemoryManager(OneMemoryStore())
        )
        intelligence = CentralIntelligence(engine, make_router())

        await drain(intelligence, "what does the owner prefer?")

        assert intelligence.last_info.memories_used == 1

    async def test_no_memories_are_injected_when_nothing_is_relevant(self):
        provider = FakeProvider(["ok"])
        engine = ConversationEngine(provider, model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router())

        await drain(intelligence, "what is the capital of France?")

        assert intelligence.last_info.memories_used == 0
        # Only the system prompt and the new message.
        assert len(provider.calls[0]) == 2

    async def test_the_override_pins_the_model(self):
        provider = FakeProvider(["ok", "ok"])
        engine = ConversationEngine(provider, model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router(coding="vendor/coder"))

        intelligence.set_override("vendor/general")
        await drain(intelligence, "write a function to parse json")

        assert provider.asked_for == ["vendor/general"]

    async def test_an_unknown_override_is_refused(self):
        """The provider decides which models exist, not the registry."""
        provider = FakeProvider(["ok"])
        provider.offered = ["vendor/general", "vendor/coder"]
        engine = ConversationEngine(provider, model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router())

        with pytest.raises(ConfigError):
            await intelligence.check_override("nope")

    async def test_an_override_the_provider_offers_is_accepted(self):
        provider = FakeProvider(["ok"])
        provider.offered = ["vendor/general", "vendor/coder"]
        engine = ConversationEngine(provider, model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router())

        await intelligence.check_override("vendor/coder")
        intelligence.set_override("vendor/coder")

        assert intelligence.override == "vendor/coder"

    async def test_an_override_is_allowed_when_the_provider_cannot_be_asked(self):
        """An unreachable provider is not proof the model name is wrong."""
        provider = FakeProvider(["ok"])

        async def failing_models():
            raise RuntimeError("the gateway is down")

        provider.models = failing_models  # type: ignore[method-assign]
        engine = ConversationEngine(provider, model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router())

        await intelligence.check_override("vendor/anything")

    async def test_an_override_is_registered_when_it_is_new(self):
        provider = FakeProvider(["ok"])
        provider.offered = ["vendor/general"]
        engine = ConversationEngine(provider, model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router())

        intelligence.set_override("vendor/other")

        entry = intelligence.router.registry.get("vendor/other")
        assert entry is not None
        assert entry.confidence is CapabilityConfidence.CONFIGURED

    def test_clearing_the_override_returns_to_routing(self):
        engine = ConversationEngine(FakeProvider(), model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router())

        intelligence.set_override("vendor/general")
        intelligence.set_override(None)

        assert intelligence.override is None

    def test_the_intelligence_does_not_call_the_provider_itself(self):
        """Central Intelligence coordinates; it holds no provider logic."""
        from casper.intelligence import central as central_module

        source = (
            central_module.__file__ and open(central_module.__file__, encoding="utf-8").read()
        )
        assert "import httpx" not in source
        assert "aiohttp" not in source
        assert "requests" not in source

    async def test_a_provider_failure_propagates(self):
        from casper.core.errors import RateLimitedError

        provider = FakeProvider([RateLimitedError("too fast")])
        engine = ConversationEngine(provider, model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router())

        with pytest.raises(RateLimitedError):
            await drain(intelligence, "hi")

    async def test_the_conversation_is_still_recorded_once(self):
        provider = FakeProvider(["an answer"])
        engine = ConversationEngine(provider, model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router())

        await drain(intelligence, "hi")

        assert len(engine.history) == 2
        assert engine.history[0].content == "hi"

    async def test_the_respond_entry_point_returns_the_metadata(self):
        provider = FakeProvider(["an answer"])
        engine = ConversationEngine(provider, model="vendor/general")
        intelligence = CentralIntelligence(engine, make_router(coding="vendor/coder"))

        result = await intelligence.respond(
            Request(text="write a function to parse json")
        )

        assert result.text == "an answer"
        assert result.info.model == "vendor/coder"
        assert result.selection.model == "vendor/coder"


# --------------------------------------------------------------------------
# context and token management
# --------------------------------------------------------------------------


class TestTokenEstimation:
    def test_the_estimate_grows_with_the_text(self):
        assert estimate_text_tokens("a" * 40) > estimate_text_tokens("a" * 8)

    def test_empty_text_costs_nothing(self):
        assert estimate_text_tokens("") == 0

    def test_a_message_carries_the_per_message_overhead(self):
        message = Message(role=Role.USER, content="hello")
        assert estimate_message_tokens(message) > estimate_text_tokens("hello")

    def test_the_total_is_the_sum_of_the_parts(self):
        messages = [
            Message(role=Role.SYSTEM, content="one"),
            Message(role=Role.USER, content="two"),
        ]
        assert estimate_tokens(messages) == sum(
            estimate_message_tokens(m) for m in messages
        )


class TestContextTrimming:
    """The trimming rules, on an engine with a short prompt.

    CASPER's own prompt is ~630 estimated tokens, so the limits here are
    relative to a deliberately short one.
    """

    def _engine(self, turns=None):
        return ConversationEngine(
            FakeProvider(turns), model="m", system_prompt="Be brief."
        )

    def test_a_request_that_fits_is_not_trimmed(self):
        engine = self._engine()
        messages, dropped = engine.context_within("hi", token_limit=100_000)
        assert dropped == []
        assert messages[-1].content == "hi"

    async def test_old_turns_are_dropped_to_fit(self):
        engine = self._engine(["a", "b"])

        async def turn():
            async for _ in engine.respond("x" * 400):
                pass

        await turn()
        await turn()

        kept, dropped = engine.context_within("y" * 400, token_limit=150)
        assert dropped
        assert len(kept) < len(engine.context("y" * 400))

    def test_the_system_prompt_is_never_dropped(self):
        engine = self._engine()
        kept, dropped = engine.context_within("hi", token_limit=30)
        assert kept[0].role is Role.SYSTEM
        assert kept[0].content == engine.system_prompt

    def test_the_new_message_is_never_dropped(self):
        engine = self._engine()
        kept, _ = engine.context_within("my question", token_limit=30)
        assert kept[-1].content == "my question"

    def test_a_message_too_large_for_the_window_is_refused(self):
        engine = self._engine()
        with pytest.raises(ContextLimitError):
            engine.context_within("x" * 10_000, token_limit=50)

    async def test_the_dropped_turns_stay_in_the_history(self):
        engine = self._engine(["a", "b"])

        async def turn(text):
            async for _ in engine.respond(text):
                pass

        await turn("x" * 400)
        await turn("y" * 400)
        before = len(engine.history)

        engine.context_within("z" * 400, token_limit=150)

        assert len(engine.history) == before

    def test_an_unknown_window_trims_nothing(self):
        engine = self._engine()
        messages, dropped = engine.context_within("hi")
        assert dropped == []
        assert messages

    async def test_a_known_window_trims_the_request(self):
        """The intelligence applies the model's window when it is known."""
        provider = FakeProvider(["a"])
        engine = ConversationEngine(
            provider, model="vendor/general", system_prompt="Be brief."
        )
        registry = ModelRegistry()
        registry.add(
            ModelEntry(
                id="vendor/general",
                provider="p",
                context_size=200,
                streaming=True,
                availability=Availability.AVAILABLE,
            )
        )
        router = ModelRouter(registry, RoutingConfig(default="vendor/general"))
        intelligence = CentralIntelligence(engine, router)

        await drain(intelligence, "x" * 400)

        # The request was trimmed to fit the window, with headroom.
        sent = provider.calls[0]
        assert estimate_tokens(sent) <= 200


class TestClassificationObject:
    def test_a_classification_reports_its_reason(self):
        result = Classification(category="coding", confidence="high", matched_terms=("code",))
        assert "code" in result.reason()

    def test_a_classification_without_terms_says_it_is_general(self):
        result = Classification(category="general", confidence="low")
        assert "general" in result.reason()
