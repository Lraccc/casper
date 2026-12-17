"""Central Intelligence: the single entry point for a request.

It coordinates the subsystems CASPER already has and adds none of its own:

1. receive the request;
2. classify the task;
3. ask the Model Router for a model;
4. let the Conversation Engine assemble the context and stream the answer,
   pulling in the Memory Service for relevant memories;
5. return the answer and the execution metadata for diagnostics.

**What it deliberately does not do.** It holds no provider-specific logic —
the provider call lives behind the `Provider` abstraction — and it does not
implement tools, agents or a fallback chain. Those belong to later phases,
and adding them here would make this the place where everything couples.

**The metadata.** Every response carries what happened: the category, the
model, why that model was chosen, how many memories were retrieved, and an
approximate token count. It is what `/route` and the logs report, and it is
how the owner can tell which model produced an answer (the known risk in
[ARCHITECTURE.md](ARCHITECTURE.md) §0.1).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from ..conversation.engine import CONTEXT_HEADROOM, ConversationEngine
from ..core.errors import ConfigError
from ..core.logging import correlated
from ..core.models import Request
from ..core.tokens import estimate_tokens
from .classifier import Classification, classify
from .registry import Availability, CapabilityConfidence, ModelEntry
from .router import ModelRouter, Selection

logger = logging.getLogger("casper.intelligence.central")


@dataclass(frozen=True, slots=True)
class ExecutionInfo:
    """What happened during a request, for diagnostics."""

    category: str
    classification_reason: str
    model: str
    routing_reason: str
    is_default_model: bool
    memories_used: int = 0
    estimated_tokens: int = 0
    seconds: float = 0.0
    #: The model the provider actually answered with, when it reports one.
    answered_by: str | None = None
    #: The provider's exact token counts, when it reports them.
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    #: The agent that handled the request, when an agent handled it.
    agent: str = ""

    def summary(self) -> str:
        """A one-line description for the CLI and the logs."""
        tokens = (
            f"{self.total_tokens} tokens"
            if self.total_tokens is not None
            else f"~{self.estimated_tokens} tokens"
        )
        return (
            f"{self.category} -> {self.model} "
            f"({self.memories_used} memory(ies), {tokens}, "
            f"{self.seconds:.2f}s)"
        )


@dataclass(frozen=True, slots=True)
class IntelligenceResponse:
    """The answer, and the metadata about how it was produced."""

    text: str
    info: ExecutionInfo
    selection: Selection = field(default=None)  # type: ignore[assignment]


class CentralIntelligence:
    """Coordinates the subsystems for one request."""

    def __init__(
        self,
        engine: ConversationEngine,
        router: ModelRouter,
        *,
        classifier=classify,
        orchestrator=None,
        selector=None,
        bus=None,
        runs=None,
        provider_calls=None,
    ) -> None:
        """Bind the intelligence to a conversation engine and a router.

        `classifier` is injectable so the tests can drive a request into a
        specific category without depending on the keyword table.

        `orchestrator` and `selector` are the agent path. When both are
        given, a request is handed to an agent, which may call tools; when
        they are not, the request is answered conversationally, exactly as
        before. The agent path is additive: the conversation engine, the
        router and the memory service are unchanged.

        `bus`, `runs` and `provider_calls` are the read-only projections a
        surface needs. They are all optional: without them the core works
        exactly as it did, and a surface simply sees nothing.
        """
        self._engine = engine
        self._router = router
        self._classify = classifier
        self._orchestrator = orchestrator
        self._selector = selector
        self._bus = bus
        self._runs = runs
        self._provider_calls = provider_calls
        self._override: str | None = None
        self._last_info: ExecutionInfo | None = None
        self._last_selection: Selection | None = None
        # One agent run at a time. The orchestrator keeps the conversation
        # and the run limits as its own state, so two overlapping agent runs
        # would read each other's messages and share one run budget.
        self._agent_lock = asyncio.Lock()

    @property
    def engine(self) -> ConversationEngine:
        """The conversation engine this coordinates."""
        return self._engine

    @property
    def router(self) -> ModelRouter:
        """The router this coordinates."""
        return self._router

    @property
    def override(self) -> str | None:
        """The owner's explicit model choice, if there is one."""
        return self._override

    @property
    def last_info(self) -> ExecutionInfo | None:
        """What happened in the last request, once it has finished."""
        return self._last_info

    def set_override(self, model_id: str | None) -> None:
        """Pin a model for the session, or clear the pin with `None`.

        This is a session choice. It does not write to the configuration, so
        it does not survive a restart.

        A model the registry has never heard of is registered on the spot,
        with its capabilities marked **configured** — the owner naming a
        model is an assertion of intent, not a verified fact about it. The
        registry's confidence level is what keeps the two apart.
        """
        if model_id is not None:
            registry = self._router.registry
            if registry.get(model_id) is None:
                registry.add(
                    ModelEntry(
                        id=model_id,
                        provider=registry.provider,
                        display_name=model_id,
                        streaming=True,
                        availability=Availability.UNKNOWN,
                        confidence=CapabilityConfidence.CONFIGURED,
                        notes="pinned for this session",
                    )
                )
            else:
                # Fail now rather than at the first request.
                registry.require(model_id)
        self._override = model_id
        logger.info(
            "model override changed",
            extra={"context": {"model": model_id or "auto"}},
        )

    async def check_override(self, model_id: str) -> None:
        """Check a model against the provider before pinning it.

        The registry knows the models the configuration names; the provider
        knows the models it can actually serve. A name the provider does not
        offer is refused here rather than failing on every request.
        """
        try:
            offered = {info.id for info in await self._engine.provider.models()}
        except Exception as exc:
            # The provider cannot be asked right now. That is not proof the
            # model is wrong, so the pin is allowed — the request will report
            # the failure if the model really is unusable.
            logger.warning(
                "the provider's model list could not be read",
                extra={"context": {"error": str(exc)}},
            )
            return
        if model_id not in offered:
            raise ConfigError(
                f"the provider does not offer a model named {model_id!r}",
                hint="run /models to see what is configured",
            )

    def classify(self, text: str) -> Classification:
        """The task classification for a request."""
        return self._classify(text)

    def select(self, text: str, *, agent: str = "") -> Selection:
        """The model selection for a request."""
        return self._router.route(
            self.classify(text), override=self._override, agent=agent
        )

    @property
    def orchestrator(self):
        """The orchestrator, when the agent path is set up."""
        return self._orchestrator

    @property
    def selector(self):
        """The agent selector, when the agent path is set up."""
        return self._selector

    async def respond(self, request: Request) -> IntelligenceResponse:
        """Answer a request, and report how it was answered.

        The answer is collected rather than streamed: this is the
        non-streaming entry point, for the one-shot `casper "..."` path. The
        streaming path is `stream`, which the CLI's interactive session uses.
        """
        chunks: list[str] = []
        async for delta in self.stream(request):
            chunks.append(delta)
        text = "".join(chunks)
        info = self.last_info
        assert info is not None  # the stream sets it before it ends
        return IntelligenceResponse(text=text, info=info, selection=self._last_selection)

    async def stream(self, request: Request) -> AsyncIterator[str]:
        """Stream the answer to a request, one text delta at a time.

        The execution metadata is available on `last_info` once the stream
        has finished.

        **The agent path.** When an orchestrator and a selector are set up,
        the request goes to an agent, which may call tools. Otherwise the
        request is answered conversationally, exactly as before.
        """
        agent_selection = self._select_agent(request.text)
        if agent_selection is not None:
            async for delta in self._stream_agent(request, agent_selection):
                yield delta
            return

        selection = self.select(request.text)
        classification = self.classify(request.text)
        memories = len(self._engine.relevant_memories(request.text))

        # When the model's window is known, the request is trimmed to fit it.
        # The engine drops the oldest turns, keeps the system prompt, the
        # memory block and the new message, and reports what it dropped.
        limit = self._token_limit(selection)
        messages, dropped = self._engine.context_within(
            request.text, token_limit=limit
        )
        estimated = estimate_tokens(messages)

        started = time.monotonic()
        with correlated(request.request_id):
            logger.info(
                "request routed",
                extra={
                    "context": {
                        "request_id": request.request_id,
                        "category": selection.category,
                        "model": selection.model,
                        "is_default": selection.is_default,
                        "reason": selection.reason,
                        "memories": memories,
                        "estimated_tokens": estimated,
                        "dropped": len(dropped),
                    }
                },
            )
            self._emit(
                "request.started",
                {
                    "source": str(request.source),
                    "conversation_id": request.conversation_id,
                },
                request.request_id,
            )
            async for delta in self._engine.respond(
                request.text,
                model=selection.model,
                token_limit=limit,
                request_id=request.request_id,
            ):
                self._emit("text.delta", {"delta": delta}, request.request_id)
                yield delta

        usage = self._engine.last_usage
        self._last_info = ExecutionInfo(
            category=selection.category,
            classification_reason=classification.reason(),
            model=selection.model,
            routing_reason=selection.reason,
            is_default_model=selection.is_default,
            memories_used=memories,
            estimated_tokens=estimated,
            seconds=round(time.monotonic() - started, 2),
            answered_by=self._engine.last_model,
            prompt_tokens=usage.prompt_tokens if usage else None,
            completion_tokens=usage.completion_tokens if usage else None,
            total_tokens=usage.total_tokens if usage else None,
        )
        self._last_selection = selection
        self._emit(
            "request.finished",
            {
                "model": selection.model,
                "routing_reason": selection.reason,
                "total_tokens": self._last_info.total_tokens,
                "seconds": self._last_info.seconds,
                "answered_by": self._last_info.answered_by,
                "agent": "",
            },
            request.request_id,
        )

    def _token_limit(self, selection: Selection) -> int | None:
        """The token budget for a selection, when the window is known.

        `None` means "not known", and nothing is trimmed. The headroom is
        kept for the answer, which is the part that grows.
        """
        entry = selection.entry
        if entry is None or not entry.context_size:
            return None
        return int(entry.context_size * CONTEXT_HEADROOM)

    def _select_agent(self, text: str):
        """The agent for a request, or `None` when there is no agent path.

        An agent is chosen when the agent path is set up. The conversation
        engine remains the fallback: an agent that is not there, or a
        selection that fails, leaves the request on the conversational path.
        """
        if self._orchestrator is None or self._selector is None:
            return None
        try:
            return self._selector.select(text)
        except KeyError as exc:
            logger.warning(
                "no agent could be selected, so the request stays conversational",
                extra={"context": {"error": str(exc)}},
            )
            return None

    async def _stream_agent(self, request: Request, agent_selection) -> AsyncIterator[str]:
        """Run the request through an agent, and report the run's metadata.

        Only the answer is yielded: the tool messages are the model's
        working notes, and printing them would put untrusted content in
        front of the owner as if it were CASPER's own words. The tool calls
        are announced by the orchestrator as they happen.

        **One conversation.** The engine's history is handed to the
        orchestrator before the run, and the run's messages are committed
        back to the engine afterwards, so there is a single thread rather
        than two that drift apart.
        """
        agent = agent_selection.agent
        selection = self.select(request.text, agent=agent.name)
        started = time.monotonic()
        # One agent run at a time. The orchestrator's history and its
        # limits are per-run state, so two overlapping runs would read each
        # other's messages and share one run budget (D34, D27).
        async with self._agent_lock:
            self._orchestrator.set_history(self._engine.history)
            with correlated(request.request_id):
                logger.info(
                    "request routed to an agent",
                    extra={
                        "context": {
                            "request_id": request.request_id,
                            "agent": agent.name,
                            "agent_reason": agent_selection.reason,
                            "model": selection.model,
                        }
                    },
                )
                self._emit(
                    "request.started",
                    {
                        "source": str(request.source),
                        "conversation_id": request.conversation_id,
                    },
                    request.request_id,
                )
                result = await self._orchestrator.run(
                    agent,
                    request.text,
                    model=selection.model,
                    request_id=request.request_id,
                )
                # Exactly this run's messages are committed — the ones the
                # orchestrator produced for this request. Reading them back
                # as a slice of the shared history would pick up another
                # surface's turn (D34).
                self._engine.commit(list(result.turn))

        # The run is kept: the tool calls and the permission decisions are
        # the agent monitor's entire content, and the intelligence layer
        # keeps only the token counts.
        if self._runs is not None:
            self._runs.record(result.history)

        usage = result.history.usage
        self._last_info = ExecutionInfo(
            category=selection.category,
            classification_reason=self.classify(request.text).reason(),
            model=selection.model,
            routing_reason=selection.reason,
            is_default_model=selection.is_default,
            memories_used=0,
            estimated_tokens=0,
            seconds=round(time.monotonic() - started, 2),
            answered_by=result.history.answered_by,
            prompt_tokens=usage.prompt_tokens if usage else None,
            completion_tokens=usage.completion_tokens if usage else None,
            total_tokens=usage.total_tokens if usage else None,
            agent=agent.name,
        )
        self._last_selection = selection
        if result.text:
            # The answer comes before the request is finished. The HUD
            # removes the streaming answer when it sees `request.finished`,
            # so an answer that arrived after it would vanish.
            self._emit("text.delta", {"delta": result.text}, request.request_id)
            yield result.text
        self._emit(
            "request.finished",
            {
                "model": selection.model,
                "routing_reason": selection.reason,
                "total_tokens": self._last_info.total_tokens,
                "seconds": self._last_info.seconds,
                "answered_by": self._last_info.answered_by,
                "agent": agent.name,
            },
            request.request_id,
        )

    def _emit(
        self, type: str, data: dict[str, Any], request_id: str = ""
    ) -> None:
        """Tell the surfaces what happened, if there are any."""
        if self._bus is None:
            return
        self._bus.emit(type, data, request_id=request_id)


__all__ = ["CentralIntelligence", "ExecutionInfo", "IntelligenceResponse"]
