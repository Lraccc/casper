"""The v1 provider adapter: a thin client over the OpenAI-compatible chat API.

Per ARCHITECTURE.md §3.2 (D9–D11):

* the base URL, the model name and the credential name all come from config —
  nothing is hardcoded here, so pointing CASPER at a paid provider later is a
  configuration change, not a code change;
* the API key is read from the OS credential store at call time and never
  appears in a file, a log, a prompt or a command-line argument;
* the adapter owns a request timeout and a bounded retry with backoff, because
  the v1 provider is free: slow, and prone to server errors mid-response;
* every failure is translated into the common error taxonomy, so the layer
  above is identical whether this talks to the local gateway or to a vendor.

The `openai` package is an optional import: if it is missing, the module still
imports and the rest of CASPER still runs, but constructing the adapter fails
loudly with a clear message (the same pattern as `core/credentials.py`).
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any, AsyncIterator, Sequence

from ..core.credentials import CredentialStore
from ..core.errors import (
    AuthError,
    ProviderError,
    ProviderTimeoutError,
    RateLimitedError,
    RefusedError,
    UnavailableError,
)
from ..core.lifecycle import Health
from ..core.logging import register_secret
from ..core.models import Message, Role, new_id
from .base import Capability, ModelInfo
from .events import EventKind, ProviderEvent, ToolCallRequest, ToolSchema, Usage

logger = logging.getLogger("casper.providers.openai_compat")


@dataclass(frozen=True, slots=True)
class ProviderSettings:
    """Everything the adapter needs to reach a provider.

    Base URL, model and credential name are configuration values. The secret
    itself is not here — it is fetched from the credential store at call time.
    """

    base_url: str
    model: str
    credential_name: str
    timeout_seconds: float = 120.0
    max_retries: int = 2
    retry_base_delay_seconds: float = 1.0


def _error_document(exc: Exception) -> dict:
    """The OpenAI error document carried by a failure, if there is one.

    An error that arrives *inside* a streamed response is raised by the SDK as
    a plain `APIError`, with the error document in `body`. The document's
    `type` field ("rate_limit_error", "authentication_error", ...) is the
    structured equivalent of the exception type, so it is what the taxonomy
    is built from.
    """
    body = getattr(exc, "body", None)
    if not isinstance(body, dict):
        return {}
    error = body.get("error")
    if isinstance(error, dict):
        body = error
    return body


def _error_kind(exc: Exception) -> str | None:
    """The OpenAI error `type` carried by a failure, if there is one."""
    kind = _error_document(exc).get("type")
    return kind if isinstance(kind, str) else None


def _error_code(exc: Exception) -> str | None:
    """The OpenAI error `code` carried by a failure, if there is one.

    The code says *which* failure it is, where the type only says what kind.
    A gateway that answers 401 for "this provider is not configured" is
    distinguishable from "the key is wrong" by its code alone.
    """
    code = _error_document(exc).get("code")
    return code if isinstance(code, str) else None


def _translate(exc: Exception) -> ProviderError:
    """Map an SDK failure onto the common taxonomy.

    The mapping is by SDK exception type — or by the structured error `type`
    the OpenAI error document carries — never by matching message text: the
    router must not have to parse provider-specific strings
    (ARCHITECTURE.md §3.2).
    """
    if isinstance(exc, ProviderError):
        # Already translated; re-wrapping would lose its type, and the type
        # is what decides whether a retry is worth making.
        return exc

    try:
        import openai
    except ImportError:  # pragma: no cover - depends on install
        return ProviderError(f"provider call failed: {exc}")

    if isinstance(exc, openai.AuthenticationError):
        return _auth_error(exc)
    if isinstance(exc, openai.PermissionDeniedError):
        return AuthError("the provider rejected the credential", hint="check the credential's permissions")
    if isinstance(exc, openai.PermissionDeniedError):
        return AuthError("the provider rejected the credential", hint="check the credential's permissions")
    if isinstance(exc, openai.RateLimitError):
        return RateLimitedError("the provider is rate limiting us")
    if isinstance(exc, openai.APITimeoutError):
        return ProviderTimeoutError("the provider did not answer in time")
    if isinstance(exc, openai.NotFoundError):
        return ProviderError("the provider does not know that model", hint="check the model name in config")
    if isinstance(exc, openai.BadRequestError):
        return ProviderError(f"the provider rejected the request: {exc}")
    if isinstance(exc, openai.APIConnectionError):
        return UnavailableError(f"the provider is unreachable: {exc}")
    if isinstance(exc, openai.APIStatusError):
        return UnavailableError(f"the provider returned HTTP {exc.status_code}")

    # An error that arrived inside a streamed response has no HTTP status, only
    # the error document; its `type` says what went wrong.
    kind = _error_kind(exc)
    if kind == "rate_limit_error":
        return RateLimitedError("the provider is rate limiting us")
    if kind == "authentication_error":
        return _auth_error(exc)
    if kind == "permission_error":
        return AuthError("the provider rejected the credential", hint="check the credential's permissions")
    if kind == "not_found_error":
        return ProviderError("the provider does not know that model", hint="check the model name in config")
    if kind == "invalid_request_error":
        return ProviderError(f"the provider rejected the request: {exc}")
    if kind in {"server_error", "overloaded_error", "api_error"}:
        return UnavailableError(f"the provider failed: {exc}")
    return ProviderError(f"provider call failed: {exc}")


def _auth_error(exc: Exception) -> ProviderError:
    """The right auth failure for the error document that came with it.

    A gateway answers 401 for more than one thing: a key that is wrong, and a
    provider it has no credentials for. The `code` says which — and telling
    the owner to check their credential when the model name is wrong sends
    them to the wrong place.
    """
    if _error_code(exc) == "provider_not_configured":
        return ProviderError(
            "the provider has no credentials for that model",
            hint="check the model name in config",
        )
    return AuthError(
        "the provider rejected the credential",
        hint="check the credential in the OS credential store",
    )


class OpenAICompatibleProvider:
    """A provider that speaks the OpenAI-compatible chat API.

    The name is deliberately generic: the same adapter serves the local
    gateway and any vendor whose endpoint is compatible.
    """

    def __init__(
        self,
        settings: ProviderSettings,
        credential_store: CredentialStore,
        *,
        name: str = "openai-compatible",
    ) -> None:
        try:
            import openai  # noqa: PLC0415 - optional dependency, resolved at runtime
        except ImportError as exc:  # pragma: no cover - depends on install
            raise ProviderError(
                "the 'openai' package is required for the provider adapter",
                hint="pip install openai",
            ) from exc

        self._openai = openai
        self._settings = settings
        self._credentials = credential_store
        self.name = name
        self._client: openai.AsyncOpenAI | None = None

    # -- credentials ------------------------------------------------------

    def _api_key(self) -> str:
        """Fetch the key from the credential store and mask it in the logs.

        The key is read when the client is built, not on every call. An auth
        failure drops the client, so a credential rotated in the OS store is
        picked up on the next request without a restart.
        """
        secret = self._credentials.get(self._settings.credential_name)
        if not secret:
            raise AuthError(
                f"no credential named {self._settings.credential_name!r} in the credential store",
                hint="add it with the provider manager, or set provider.credential_name in config",
            )
        register_secret(secret)
        return secret

    # -- client -----------------------------------------------------------

    def _get_client(self):
        """The API client, built on first use.

        Built lazily so that constructing the adapter — and therefore starting
        CASPER — never requires a credential to be present.
        """
        if self._client is None:
            self._client = self._openai.AsyncOpenAI(
                base_url=self._settings.base_url,
                api_key=self._api_key(),
                timeout=self._settings.timeout_seconds,
                # Retries are the adapter's job, not the SDK's: the adapter must
                # not re-send a request that already produced output.
                max_retries=0,
            )
        return self._client

    def _reset_client(self) -> None:
        """Drop the cached client so the next call rebuilds it.

        Used after an auth failure, so a credential rotated in the OS store is
        picked up without a restart.
        """
        self._client = None

    # -- provider contract -------------------------------------------------

    async def capabilities(self) -> frozenset[Capability]:
        """What the configured provider supports.

        The OpenAI-compatible surface guarantees streaming. Tools and vision
        are not assumed: the adapter does not know whether the configured
        endpoint supports them, so it reports only what it can rely on.
        """
        return frozenset({Capability.STREAMING})

    async def models(self) -> list[ModelInfo]:
        """The models the provider offers.

        The compatible interface reports model ids but no capability or cost
        metadata, so cost stays `None` and the router cannot invent a price.
        """
        client = self._get_client()
        try:
            listing = await client.models.list()
        except Exception as exc:
            raise _translate(exc) from exc
        return [ModelInfo(id=item.id) for item in listing.data]

    async def health(self) -> Health:
        """Whether the provider is reachable and the credential works."""
        try:
            await self.models()
        except ProviderError as exc:
            logger.warning(
                "provider health check failed",
                extra={"context": {"provider": self.name, "error": str(exc)}},
            )
            return Health.DEGRADED
        return Health.UP

    def complete(
        self, messages: Sequence[Message], *, model: str | None = None
    ) -> AsyncIterator[str]:
        """Stream the answer as text deltas.

        Retries only cover failures that happened before any text was
        produced: once a delta has been yielded, a failure is reported rather
        than retried, so a partial answer is never duplicated.
        """
        return self._text_only(self.complete_events(messages, model=model))

    def complete_events(
        self,
        messages: Sequence[Message],
        *,
        model: str | None = None,
        tools: Sequence[ToolSchema] = (),
    ) -> AsyncIterator[ProviderEvent]:
        """Stream the answer as events: text, tool calls and usage (D24).

        Tool calls arrive fragmented — the provider streams a call's name in
        one chunk and its arguments in pieces — so they are reassembled by
        index and emitted as one complete event each, after the text.
        """
        return self._stream(messages, model or self._settings.model, tools)

    async def _text_only(
        self, events: AsyncIterator[ProviderEvent]
    ) -> AsyncIterator[str]:
        """The text of an event stream, and nothing else."""
        async for event in events:
            if event.kind is EventKind.TEXT:
                yield event.text

    async def _stream(
        self,
        messages: Sequence[Message],
        model: str,
        tools: Sequence[ToolSchema] = (),
    ) -> AsyncIterator[ProviderEvent]:
        payload = [_to_payload(message) for message in messages]
        attempts = self._settings.max_retries + 1
        delay = self._settings.retry_base_delay_seconds

        for attempt in range(1, attempts + 1):
            produced = False
            calls = _ToolCallAccumulator()
            usage: Usage | None = None
            answered_by = ""
            try:
                client = self._get_client()
                request: dict[str, Any] = {
                    "model": model,
                    "messages": payload,
                    "stream": True,
                    # The compatible API reports exact token counts when asked
                    # for them; they are the provider's own accounting, not an
                    # estimate.
                    "stream_options": {"include_usage": True},
                }
                if tools:
                    request["tools"] = [schema.to_wire() for schema in tools]
                stream = await client.chat.completions.create(**request)
                async for chunk in stream:
                    answered_by = getattr(chunk, "model", "") or answered_by
                    text = _delta_text(chunk)
                    if text:
                        produced = True
                        yield ProviderEvent(
                            kind=EventKind.TEXT, text=text, model=answered_by
                        )
                    calls.add(chunk)
                    chunk_usage = _chunk_usage(chunk)
                    if chunk_usage is not None:
                        usage = chunk_usage
                for call in calls.finish():
                    yield ProviderEvent(
                        kind=EventKind.TOOL_CALL,
                        tool_call=call,
                        model=answered_by,
                    )
                if usage is not None:
                    yield ProviderEvent(
                        kind=EventKind.USAGE, usage=usage, model=answered_by
                    )
                return
            except Exception as exc:
                error = _translate(exc)
                if produced:
                    # The answer was already partly delivered; re-sending would
                    # duplicate text the caller has already seen.
                    raise error from exc
                if isinstance(error, AuthError):
                    # The cached client holds the rejected key; drop it so a
                    # rotated credential is picked up on the next request.
                    self._reset_client()
                if attempt == attempts or not _is_retryable(error):
                    raise error from exc
                logger.warning(
                    "provider call failed, retrying",
                    extra={
                        "context": {
                            "provider": self.name,
                            "model": model,
                            "attempt": attempt,
                            "error": str(error),
                        }
                    },
                )
                await asyncio.sleep(delay)
                delay *= 2


def _is_retryable(error: ProviderError) -> bool:
    """Whether retrying the same request could plausibly succeed.

    An auth failure or a rejected request will fail again; a rate limit, a
    timeout or an unreachable provider may not.
    """
    return isinstance(error, (RateLimitedError, ProviderTimeoutError, UnavailableError))


def _delta_text(chunk) -> str:
    """The text in one streamed chunk, if any."""
    choices = getattr(chunk, "choices", None)
    if not choices:
        return ""
    delta = getattr(choices[0], "delta", None)
    return getattr(delta, "content", None) or ""


def _delta_tool_calls(chunk) -> list:
    """The tool-call fragments in one streamed chunk, if any."""
    choices = getattr(chunk, "choices", None)
    if not choices:
        return []
    delta = getattr(choices[0], "delta", None)
    fragments = getattr(delta, "tool_calls", None)
    return list(fragments or [])


def _chunk_usage(chunk) -> Usage | None:
    """The provider's token accounting in one streamed chunk, if any."""
    raw = getattr(chunk, "usage", None)
    if raw is None:
        return None
    return Usage(
        prompt_tokens=int(getattr(raw, "prompt_tokens", 0) or 0),
        completion_tokens=int(getattr(raw, "completion_tokens", 0) or 0),
        total_tokens=int(getattr(raw, "total_tokens", 0) or 0),
    )


class _ToolCallAccumulator:
    """Reassembles the tool-call fragments of one response.

    The provider streams a call's name in one chunk and its arguments in
    pieces, all tagged with the call's `index`. The gateway is not assumed to
    deliver them in one piece — the live probe showed it did, but that is not
    a guarantee.
    """

    def __init__(self) -> None:
        self._calls: dict[int, dict[str, Any]] = {}

    def add(self, chunk) -> None:
        """Take the tool-call fragments of one chunk."""
        for fragment in _delta_tool_calls(chunk):
            index = getattr(fragment, "index", None)
            if not isinstance(index, int):
                index = 0
            entry = self._calls.setdefault(
                index, {"id": "", "name": "", "arguments": ""}
            )
            call_id = getattr(fragment, "id", None)
            if call_id:
                entry["id"] = call_id
            function = getattr(fragment, "function", None)
            if function is None:
                continue
            name = getattr(function, "name", None)
            if name:
                entry["name"] = name
            arguments = getattr(function, "arguments", None)
            if arguments:
                entry["arguments"] += arguments

    def finish(self) -> list[ToolCallRequest]:
        """The reassembled calls, in the order the provider numbered them."""
        finished: list[ToolCallRequest] = []
        for index in sorted(self._calls):
            entry = self._calls[index]
            raw = entry["arguments"]
            parsed: dict[str, Any] = {}
            error: str | None = None
            if raw.strip():
                try:
                    decoded = json.loads(raw)
                except json.JSONDecodeError as exc:
                    decoded = None
                    error = f"the arguments are not valid JSON: {exc.msg}"
                if isinstance(decoded, dict):
                    parsed = decoded
                elif error is None:
                    error = "the arguments are not a JSON object"
            finished.append(
                ToolCallRequest(
                    call_id=entry["id"] or new_id(),
                    name=entry["name"],
                    arguments=parsed,
                    raw_arguments=raw,
                    parse_error=error,
                )
            )
        return finished


def _to_payload(message: Message) -> dict[str, Any]:
    """A CASPER message as the wire format."""
    role = {
        Role.SYSTEM: "system",
        Role.USER: "user",
        Role.ASSISTANT: "assistant",
        Role.TOOL: "tool",
    }[message.role]
    payload: dict[str, Any] = {"role": role, "content": message.content}
    if message.role is Role.ASSISTANT and message.tool_calls:
        payload["tool_calls"] = [
            {
                "id": call.call_id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(call.arguments),
                },
            }
            for call in message.tool_calls
        ]
    if message.role is Role.TOOL and message.tool_call_id:
        payload["tool_call_id"] = message.tool_call_id
    return payload


__all__ = [
    "OpenAICompatibleProvider",
    "ProviderSettings",
]
