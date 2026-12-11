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
    def __init__(self, content):
        self.content = content


class FakeChoice:
    def __init__(self, content):
        self.delta = FakeDelta(content)


class FakeChunk:
    def __init__(self, content):
        self.choices = [FakeChoice(content)]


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
