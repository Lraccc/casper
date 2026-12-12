"""The provider adapter.

The adapter is thin on purpose, so what matters is that it does the small set
of things it promises: reads nothing hardcoded, keeps the key out of the logs,
retries only what is worth retrying, and never re-sends a request that already
produced output.
"""

from __future__ import annotations

import pytest

from casper.core.credentials import InMemoryCredentialStore
from casper.core.errors import (
    AuthError,
    ProviderError,
    ProviderTimeoutError,
    RateLimitedError,
    UnavailableError,
)
from casper.core.lifecycle import Health
from casper.core.logging import MASK
from casper.core.models import Message, Role
from casper.providers.base import Capability
from casper.providers.events import EventKind, ProviderEvent, ToolSchema
from casper.providers.openai_compat import (
    OpenAICompatibleProvider,
    ProviderSettings,
    _translate,
)


class FakeStream:
    """A streamed chat completion."""

    def __init__(self, chunks):
        self._chunks = chunks

    def __aiter__(self):
        async def gen():
            for chunk in self._chunks:
                yield chunk

        return gen()


class FakeDelta:
    def __init__(self, content, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls


class FakeChoice:
    def __init__(self, content, tool_calls=None):
        self.delta = FakeDelta(content, tool_calls)


class FakeChunk:
    def __init__(self, content, tool_calls=None, usage=None, model="probe/model"):
        self.choices = [FakeChoice(content, tool_calls)]
        self.usage = usage
        self.model = model


class FakeFunction:
    def __init__(self, name=None, arguments=None):
        self.name = name
        self.arguments = arguments


class FakeToolCallFragment:
    """One fragment of a streamed tool call."""

    def __init__(self, index=0, call_id=None, name=None, arguments=None):
        self.index = index
        self.id = call_id
        self.function = FakeFunction(name, arguments)


class FakeUsage:
    def __init__(self, prompt=0, completion=0, total=0):
        self.prompt_tokens = prompt
        self.completion_tokens = completion
        self.total_tokens = total


class FakeModels:
    def __init__(self, items):
        self.data = items


class FakeItem:
    def __init__(self, model_id):
        self.id = model_id


class FakeCompletions:
    """Stands in for `client.chat.completions`.

    `failures` is a list of exceptions raised before any chunk; each attempt
    pops one. Once `chunks` is reached, the stream succeeds.
    """

    def __init__(self, failures=None, chunks=None):
        self.failures = list(failures or [])
        self.chunks = chunks or []
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.failures:
            raise self.failures.pop(0)
        return FakeStream(self.chunks)


class FakeClient:
    def __init__(self, completions, models=None):
        self.chat = type("Chat", (), {"completions": completions})()
        self.models = type("Models", (), {"list": self._list})()
        self._models = models or []

    async def _list(self):
        return FakeModels(self._models)


def make_provider(tmp_path, **overrides):
    settings = ProviderSettings(
        base_url="http://127.0.0.1:20128/v1",
        model="probe/model",
        credential_name="omniroute",
        timeout_seconds=1.0,
        max_retries=2,
        retry_base_delay_seconds=0.01,
        **overrides,
    )
    store = InMemoryCredentialStore()
    store.set("omniroute", "sk-secret-canary-value")
    provider = OpenAICompatibleProvider(settings, store)
    return provider, settings, store


class TestCredentials:
    def test_missing_credential_raises_auth_error(self):
        settings = ProviderSettings(
            base_url="http://x/v1", model="m", credential_name="absent"
        )
        provider = OpenAICompatibleProvider(settings, InMemoryCredentialStore())
        with pytest.raises(AuthError) as exc:
            provider._api_key()
        assert "absent" in str(exc.value)

    def test_credential_is_masked_in_the_logs(self):
        provider, _, _ = make_provider(None)
        provider._api_key()
        from casper.core.logging import redact

        masked = redact({"key": "sk-secret-canary-value"})["key"]
        assert masked == MASK
        assert "sk-secret-canary-value" not in masked

    def test_client_is_not_built_until_first_use(self):
        """Constructing the adapter must not require a credential."""
        settings = ProviderSettings(
            base_url="http://x/v1", model="m", credential_name="absent"
        )
        provider = OpenAICompatibleProvider(settings, InMemoryCredentialStore())
        assert provider._client is None


class TestStreaming:
    async def test_streams_text_deltas(self):
        provider, _, _ = make_provider(None)
        completions = FakeCompletions(
            chunks=[FakeChunk("Hel"), FakeChunk("lo"), FakeChunk(None)]
        )
        provider._client = FakeClient(completions)

        out = [
            text
            async for text in provider.complete(
                [Message(role=Role.USER, content="hi")]
            )
        ]
        assert out == ["Hel", "lo"]

    async def test_messages_are_sent_as_payload(self):
        provider, _, _ = make_provider(None)
        completions = FakeCompletions(chunks=[FakeChunk("ok")])
        provider._client = FakeClient(completions)

        async for _ in provider.complete(
            [
                Message(role=Role.SYSTEM, content="be calm"),
                Message(role=Role.USER, content="hi"),
            ]
        ):
            pass

        sent = completions.calls[0]["messages"]
        assert sent == [
            {"role": "system", "content": "be calm"},
            {"role": "user", "content": "hi"},
        ]
        assert completions.calls[0]["model"] == "probe/model"
        assert completions.calls[0]["stream"] is True

    async def test_explicit_model_overrides_the_configured_one(self):
        provider, _, _ = make_provider(None)
        completions = FakeCompletions(chunks=[FakeChunk("ok")])
        provider._client = FakeClient(completions)

        async for _ in provider.complete(
            [Message(role=Role.USER, content="hi")], model="other/model"
        ):
            pass

        assert completions.calls[0]["model"] == "other/model"


class TestRetry:
    async def test_transient_failure_is_retried(self):
        provider, _, _ = make_provider(None)
        completions = FakeCompletions(
            failures=[UnavailableError("down")], chunks=[FakeChunk("ok")]
        )
        provider._client = FakeClient(completions)

        out = [
            text
            async for text in provider.complete(
                [Message(role=Role.USER, content="hi")]
            )
        ]
        assert out == ["ok"]
        assert len(completions.calls) == 2

    async def test_auth_failure_is_not_retried(self):
        provider, _, _ = make_provider(None)
        completions = FakeCompletions(failures=[AuthError("nope")])
        provider._client = FakeClient(completions)

        with pytest.raises(AuthError):
            async for _ in provider.complete(
                [Message(role=Role.USER, content="hi")]
            ):
                pass
        assert len(completions.calls) == 1

    async def test_auth_failure_drops_the_cached_client(self):
        """A rotated credential must be picked up without a restart."""
        provider, _, _ = make_provider(None)
        provider._client = FakeClient(FakeCompletions(failures=[AuthError("nope")]))

        with pytest.raises(AuthError):
            async for _ in provider.complete(
                [Message(role=Role.USER, content="hi")]
            ):
                pass
        assert provider._client is None

    async def test_retries_are_bounded(self):
        provider, _, _ = make_provider(None)
        completions = FakeCompletions(
            failures=[UnavailableError("down")] * 5
        )
        provider._client = FakeClient(completions)

        with pytest.raises(UnavailableError):
            async for _ in provider.complete(
                [Message(role=Role.USER, content="hi")]
            ):
                pass
        # max_retries=2 means three attempts in total.
        assert len(completions.calls) == 3

    async def test_failure_after_output_is_not_retried(self):
        """A partial answer must never be duplicated by a retry."""
        provider, _, _ = make_provider(None)

        class Exploding:
            def __init__(self):
                self.calls = 0

            async def create(self, **kwargs):
                self.calls += 1
                return self._stream()

            def _stream(self):
                async def gen():
                    yield FakeChunk("partial")
                    raise UnavailableError("mid-response failure")

                return gen()

        completions = Exploding()
        provider._client = FakeClient(completions)

        seen = []
        with pytest.raises(UnavailableError):
            async for text in provider.complete(
                [Message(role=Role.USER, content="hi")]
            ):
                seen.append(text)

        assert seen == ["partial"]
        assert completions.calls == 1


class TestErrorMapping:
    """The SDK exceptions need a real response object to construct."""

    def _response(self):
        httpx2 = pytest.importorskip("httpx2")
        request = httpx2.Request("POST", "http://x/v1/chat/completions")
        return httpx2.Response(401, request=request)

    def test_sdk_errors_map_to_the_taxonomy(self):
        openai = pytest.importorskip("openai")
        response = self._response()

        assert isinstance(
            _translate(openai.AuthenticationError("x", response=response, body=None)),
            AuthError,
        )
        assert isinstance(
            _translate(openai.RateLimitError("x", response=response, body=None)),
            RateLimitedError,
        )
        assert isinstance(
            _translate(openai.APITimeoutError(request=response.request)),
            ProviderTimeoutError,
        )
        assert isinstance(
            _translate(openai.APIConnectionError(request=response.request)),
            UnavailableError,
        )

    def test_already_translated_errors_keep_their_type(self):
        """Re-wrapping would lose the type that decides whether to retry."""
        original = RateLimitedError("slow down")
        assert _translate(original) is original

    def test_unknown_error_becomes_a_provider_error(self):
        assert isinstance(_translate(ValueError("odd")), ProviderError)

    def _streamed_error(self, error_document):
        """The exception the SDK raises for an error inside a stream.

        A gateway that answers HTTP 200 and then sends an error frame has no
        status code to classify by — only the error document.
        """
        openai = pytest.importorskip("openai")
        httpx2 = pytest.importorskip("httpx2")
        request = httpx2.Request("POST", "http://x/v1/chat/completions")
        return openai.APIError(
            error_document.get("message", "failed"),
            request,
            body=error_document,
        )

    def test_streamed_rate_limit_maps_to_rate_limited(self):
        """A rate limit inside the stream must be retryable."""
        exc = self._streamed_error(
            {
                "message": "All credentials for the model are cooling down",
                "type": "rate_limit_error",
                "code": "model_cooldown",
            }
        )
        assert isinstance(_translate(exc), RateLimitedError)

    def test_streamed_authentication_failure_maps_to_auth_error(self):
        """A rejected credential inside the stream must not be retried."""
        exc = self._streamed_error(
            {"message": "Invalid API key", "type": "authentication_error"}
        )
        assert isinstance(_translate(exc), AuthError)

    def test_streamed_unknown_type_becomes_a_provider_error(self):
        """An unrecognised error type stays in the generic bucket."""
        exc = self._streamed_error({"message": "odd", "type": "something_else"})
        assert type(_translate(exc)) is ProviderError

    def test_a_rejected_key_is_an_auth_error(self):
        """A genuine credential rejection points at the credential."""
        openai = pytest.importorskip("openai")
        httpx2 = pytest.importorskip("httpx2")
        request = httpx2.Request("GET", "http://x/v1/models")
        response = httpx2.Response(401, request=request)
        exc = openai.AuthenticationError(
            "invalid api key", response=response, body={"code": "invalid_api_key"}
        )
        assert isinstance(_translate(exc), AuthError)

    def test_an_unconfigured_provider_is_not_blamed_on_the_credential(self):
        """A gateway that answers 401 for an unknown provider says so.

        Telling the owner to check their credential when the model name is
        wrong sends them to the wrong place.
        """
        openai = pytest.importorskip("openai")
        httpx2 = pytest.importorskip("httpx2")
        request = httpx2.Request("POST", "http://x/v1/chat/completions")
        response = httpx2.Response(401, request=request)
        exc = openai.AuthenticationError(
            "No active credentials for provider: nonexistent.",
            response=response,
            body={
                "message": "No active credentials for provider: nonexistent.",
                "type": "authentication_error",
                "code": "provider_not_configured",
            },
        )
        error = _translate(exc)
        assert not isinstance(error, AuthError)
        assert "model name" in str(error)


class TestStreamedErrorHandling:
    """Errors the gateway delivers inside a stream, as it does in practice."""

    async def test_streamed_rate_limit_is_retried(self):
        provider, _, _ = make_provider(None)
        completions = FakeCompletions(
            failures=[_translate(_streamed_rate_limit())],
            chunks=[FakeChunk("ok")],
        )
        provider._client = FakeClient(completions)

        out = [
            text
            async for text in provider.complete(
                [Message(role=Role.USER, content="hi")]
            )
        ]
        assert out == ["ok"]
        assert len(completions.calls) == 2


def _streamed_rate_limit():
    """A rate-limit failure as it arrives inside a streamed response."""
    import openai

    httpx2 = pytest.importorskip("httpx2")
    request = httpx2.Request("POST", "http://x/v1/chat/completions")
    return openai.APIError(
        "All credentials for the model are cooling down",
        request,
        body={
            "message": "All credentials for the model are cooling down",
            "type": "rate_limit_error",
            "code": "model_cooldown",
        },
    )


class TestModelsAndHealth:
    async def test_models_are_listed_without_cost(self):
        provider, _, _ = make_provider(None)
        provider._client = FakeClient(
            FakeCompletions(), models=[FakeItem("a/model"), FakeItem("b/model")]
        )

        models = await provider.models()
        assert [m.id for m in models] == ["a/model", "b/model"]
        assert all(m.input_cost_per_mtok is None for m in models)

    async def test_health_is_up_when_models_are_listed(self):
        provider, _, _ = make_provider(None)
        provider._client = FakeClient(FakeCompletions(), models=[FakeItem("a")])
        assert await provider.health() is Health.UP

    async def test_health_is_degraded_when_the_provider_fails(self):
        provider, _, _ = make_provider(None)

        class FailingModels:
            async def list(self):
                raise UnavailableError("gateway down")

        client = FakeClient(FakeCompletions())
        client.models = type("Models", (), {"list": FailingModels().list})()
        provider._client = client

        assert await provider.health() is Health.DEGRADED

    async def test_capabilities_report_only_what_is_guaranteed(self):
        provider, _, _ = make_provider(None)
        caps = await provider.capabilities()
        assert Capability.STREAMING in caps
        assert Capability.TOOLS not in caps


class TestProviderEvents:
    """The event contract the orchestrator speaks (D24)."""

    async def _events(self, provider, chunks, **kwargs):
        provider._client = FakeClient(FakeCompletions(chunks=chunks))
        return [
            event
            async for event in provider.complete_events(
                [Message(role=Role.USER, content="hi")], **kwargs
            )
        ]

    async def test_text_becomes_text_events(self):
        provider, _, _ = make_provider(None)
        events = await self._events(provider, [FakeChunk("Hel"), FakeChunk("lo")])
        assert [event.kind for event in events] == [
            EventKind.TEXT,
            EventKind.TEXT,
        ]
        assert [event.text for event in events] == ["Hel", "lo"]

    async def test_chunks_without_choices_are_skipped(self):
        provider, _, _ = make_provider(None)
        empty = FakeChunk(None)
        empty.choices = []
        events = await self._events(provider, [empty, FakeChunk("ok")])
        assert [event.text for event in events] == ["ok"]

    async def test_tool_call_fragments_are_reassembled(self):
        """The arguments arrive in pieces and must arrive as one call."""
        provider, _, _ = make_provider(None)
        events = await self._events(
            provider,
            [
                FakeChunk(
                    None,
                    tool_calls=[
                        FakeToolCallFragment(
                            0, call_id="call_1", name="read_file", arguments='{"pa'
                        )
                    ],
                ),
                FakeChunk(
                    None,
                    tool_calls=[
                        FakeToolCallFragment(0, arguments='th": "a.py"}')
                    ],
                ),
            ],
        )

        calls = [e.tool_call for e in events if e.kind is EventKind.TOOL_CALL]
        assert len(calls) == 1
        assert calls[0].call_id == "call_1"
        assert calls[0].name == "read_file"
        assert calls[0].arguments == {"path": "a.py"}
        assert calls[0].parse_error is None

    async def test_several_tool_calls_yield_several_events(self):
        provider, _, _ = make_provider(None)
        events = await self._events(
            provider,
            [
                FakeChunk(
                    None,
                    tool_calls=[
                        FakeToolCallFragment(
                            0, call_id="a", name="one", arguments="{}"
                        ),
                        FakeToolCallFragment(
                            1, call_id="b", name="two", arguments="{}"
                        ),
                    ],
                )
            ],
        )
        calls = [e.tool_call for e in events if e.kind is EventKind.TOOL_CALL]
        assert [c.name for c in calls] == ["one", "two"]

    async def test_malformed_arguments_are_reported_not_raised(self):
        provider, _, _ = make_provider(None)
        events = await self._events(
            provider,
            [
                FakeChunk(
                    None,
                    tool_calls=[
                        FakeToolCallFragment(
                            0, call_id="a", name="read_file", arguments="{not json"
                        )
                    ],
                )
            ],
        )
        call = next(e.tool_call for e in events if e.kind is EventKind.TOOL_CALL)
        assert call.arguments == {}
        assert "not valid JSON" in call.parse_error

    async def test_usage_is_captured(self):
        provider, _, _ = make_provider(None)
        events = await self._events(
            provider,
            [
                FakeChunk("ok"),
                FakeChunk(None, usage=FakeUsage(4, 43, 47)),
            ],
        )
        usage = next(e.usage for e in events if e.kind is EventKind.USAGE)
        assert (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens) == (
            4,
            43,
            47,
        )

    async def test_the_real_model_id_is_carried(self):
        """The provider reports which model answered; it is not the one asked for."""
        provider, _, _ = make_provider(None)
        events = await self._events(
            provider, [FakeChunk("ok", model="real/model")]
        )
        assert events[0].model == "real/model"

    async def test_usage_is_requested(self):
        provider, _, _ = make_provider(None)
        completions = FakeCompletions(chunks=[FakeChunk("ok")])
        provider._client = FakeClient(completions)

        async for _ in provider.complete_events(
            [Message(role=Role.USER, content="hi")]
        ):
            pass

        assert completions.calls[0]["stream_options"] == {"include_usage": True}

    async def test_tools_are_sent_as_schemas(self):
        provider, _, _ = make_provider(None)
        completions = FakeCompletions(chunks=[FakeChunk("ok")])
        provider._client = FakeClient(completions)

        async for _ in provider.complete_events(
            [Message(role=Role.USER, content="hi")],
            tools=[
                ToolSchema(
                    name="read_file",
                    description="read a file",
                    parameters={"type": "object", "properties": {}},
                )
            ],
        ):
            pass

        sent = completions.calls[0]["tools"]
        assert sent[0]["type"] == "function"
        assert sent[0]["function"]["name"] == "read_file"

    async def test_no_tools_means_no_tool_key(self):
        provider, _, _ = make_provider(None)
        completions = FakeCompletions(chunks=[FakeChunk("ok")])
        provider._client = FakeClient(completions)

        async for _ in provider.complete_events(
            [Message(role=Role.USER, content="hi")]
        ):
            pass

        assert "tools" not in completions.calls[0]

    async def test_complete_still_yields_plain_text(self):
        """The text-only contract keeps its exact meaning."""
        provider, _, _ = make_provider(None)
        provider._client = FakeClient(
            FakeCompletions(
                chunks=[
                    FakeChunk(
                        None,
                        tool_calls=[
                            FakeToolCallFragment(
                                0, call_id="a", name="read_file", arguments="{}"
                            )
                        ],
                    ),
                    FakeChunk("done"),
                ]
            )
        )

        out = [
            text
            async for text in provider.complete(
                [Message(role=Role.USER, content="hi")]
            )
        ]
        assert out == ["done"]

    async def test_a_tool_call_message_is_sent_with_its_id(self):
        """The provider needs the call id back with the result."""
        from casper.core.models import ToolCall

        provider, _, _ = make_provider(None)
        completions = FakeCompletions(chunks=[FakeChunk("ok")])
        provider._client = FakeClient(completions)

        async for _ in provider.complete(
            [
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=(
                        ToolCall(
                            call_id="call_1",
                            name="read_file",
                            arguments={"path": "a.py"},
                            agent="general",
                        ),
                    ),
                ),
                Message(role=Role.TOOL, content="contents", tool_call_id="call_1"),
            ]
        ):
            pass

        sent = completions.calls[0]["messages"]
        assert sent[0]["tool_calls"][0]["id"] == "call_1"
        assert sent[1]["tool_call_id"] == "call_1"
