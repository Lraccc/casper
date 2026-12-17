"""The local HTTP server: the core's face.

The owner approved serving the HUD from the core process. One Python
process exposes a loopback-bound HTTP API and an event stream, and serves
the built static bundle. Node is a build-time dependency only; nothing in
the running system needs it.

**The security model, in one paragraph.** The server binds to `127.0.0.1`
and never to a wildcard address, so it is not reachable from the network.
Every request must carry the per-session token in a header, so a page
loaded from another origin in the owner's own browser cannot drive it. No
CORS headers are sent, so a cross-origin page cannot even read a response.
The server exposes no way to run a tool directly: a request that would
cause a side effect goes through the same gate as a terminal request, and
the gate decides.

**The server never holds state.** Every fact it returns is read from the
core at the moment it is asked for. The exception is the permission answer
transport, which is a promise the HUD prompt is already waiting on — the
gate still decides, and still records one audit entry.
"""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import secrets
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable
from urllib.parse import parse_qs, unquote, urlparse

from ..core.config import UserSettings
from ..core.events import EventBus
from ..core.lifecycle import Health
from ..core.models import Request, Source
from ..core.provider_trace import ProviderCallLog
from ..permissions.audit import AuditLog
from ..permissions.composite import HudApprovalPrompt

logger = logging.getLogger("casper.hud.server")

#: The header the token travels in. A header, not a query string: a URL
#: ends up in the browser's history and in the server's access log.
TOKEN_HEADER = "x-casper-token"

#: The host names the server answers to. A request whose `Host` header
#: names anything else is refused: a rebound DNS name resolves to
#: 127.0.0.1, and without this check a foreign page could talk to the
#: core through the owner's own browser.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


@dataclass(slots=True)
class HudContext:
    """Everything the server reads from, and writes to.

    The server is handed the core's own objects rather than reaching for
    them, so it never has to know how the core is assembled — and a test
    can hand it fakes.
    """

    #: The event bus the HUD listens to.
    bus: EventBus
    #: The audit log the permission view reads.
    audit: AuditLog | None = None
    #: The retained runs the agent monitor reads.
    runs: Any = None
    #: The provider calls the trace view reads.
    provider_calls: ProviderCallLog | None = None
    #: The conversations the browser reads and writes.
    conversations: Any = None
    #: The memories the browser reads and writes.
    memory: Any = None
    #: The intelligence the chat window talks to.
    intelligence: Any = None
    #: The core, for its health report.
    core: Any = None
    #: The voice subsystem, for its state.
    voice: Any = None
    #: The owner-facing settings.
    settings: UserSettings = field(default_factory=UserSettings)
    #: Where the settings are written back to.
    settings_path: Path | None = None
    #: The HUD's approval prompt, for the answer endpoint.
    approval: HudApprovalPrompt | None = None
    #: The built HUD bundle, if there is one.
    bundle_dir: Path | None = None


class HudServer:
    """Serves the HUD: the API, the event stream, and the static bundle.

    Written on the standard library's `asyncio` streams rather than a web
    framework: the house rule is that the standard library wins, and the
    surface here is small enough that a framework would be a dependency
    with nothing to gain.
    """

    def __init__(
        self,
        context: HudContext,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
    ) -> None:
        """Bind the server to a context and an address.

        The host defaults to loopback and should stay there. A wildcard
        bind would expose the owner's conversations, memories and
        permission panel to the network.
        """
        self._context = context
        self._host = host
        self._port = port
        #: The per-session token. Generated at startup, printed to the
        #: console, and required on every request.
        self._token = secrets.token_urlsafe(32)
        self._server: asyncio.AbstractServer | None = None
        self._connections: set[asyncio.StreamWriter] = set()
        self._sse_clients: set[asyncio.StreamWriter] = set()
        self._pump: asyncio.Task[None] | None = None

    @property
    def token(self) -> str:
        """The per-session token."""
        return self._token

    @property
    def context(self) -> HudContext:
        """The core objects the server reads from."""
        return self._context

    def bind(
        self,
        *,
        intelligence: Any = None,
        audit: AuditLog | None = None,
    ) -> None:
        """Bind the objects that are built after the server starts.

        The intelligence and the audit log are assembled with the session,
        after the server is listening. The server reads them at the moment
        a request asks for them, so a late binding is enough.
        """
        if intelligence is not None:
            self._context.intelligence = intelligence
        if audit is not None:
            self._context.audit = audit

    @property
    def port(self) -> int:
        """The port the server is listening on."""
        if self._server is None:
            return self._port
        for socket in self._server.sockets or ():
            return int(socket.getsockname()[1])
        return self._port

    @property
    def url(self) -> str:
        """The address the HUD is served at."""
        return f"http://{self._host}:{self.port}/"

    async def start(self) -> None:
        """Start listening."""
        self._server = await asyncio.start_server(
            self._handle, self._host, self._port
        )
        self._pump = asyncio.create_task(self._pump_events())
        logger.info(
            "the HUD server is listening",
            extra={"context": {"host": self._host, "port": self.port}},
        )

    async def stop(self) -> None:
        """Stop listening, and close every connection."""
        if self._pump is not None:
            self._pump.cancel()
            try:
                await self._pump
            except asyncio.CancelledError:
                pass
            self._pump = None
        for writer in list(self._sse_clients):
            _close(writer)
        self._sse_clients.clear()
        for writer in list(self._connections):
            _close(writer)
        self._connections.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    # -- the event pump ----------------------------------------------------

    async def _pump_events(self) -> None:
        """Read the bus and write to every connected surface."""
        queue = self._context.bus.subscribe()
        try:
            while True:
                event = await queue.get()
                await self._broadcast(event)
        except asyncio.CancelledError:
            raise
        finally:
            self._context.bus.unsubscribe(queue)

    async def _broadcast(self, event) -> None:
        """Send one event to every connected surface."""
        if not self._sse_clients:
            return
        payload = _json_bytes(event.to_dict())
        frame = (
            f"event: {event.type}\n"
            f"data: {payload.decode('utf-8')}\n\n"
        ).encode("utf-8")
        for writer in list(self._sse_clients):
            try:
                writer.write(frame)
                await writer.drain()
            except (ConnectionError, RuntimeError):
                _close(writer)
                self._sse_clients.discard(writer)

    # -- connections -------------------------------------------------------

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """One connection: read a request, answer it."""
        self._connections.add(writer)
        try:
            while True:
                request = await _read_request(reader)
                if request is None:
                    return
                method, path, headers, body = request
                keep_alive = await self._respond(writer, method, path, headers, body)
                if not keep_alive:
                    return
                if headers.get("connection", "").lower() == "close":
                    return
        except (ConnectionError, asyncio.IncompleteReadError):
            return
        except Exception as exc:
            logger.warning(
                "a HUD connection failed",
                extra={"context": {"error": str(exc)}},
            )
        finally:
            self._connections.discard(writer)
            _close(writer)

    async def _respond(
        self,
        writer: asyncio.StreamWriter,
        method: str,
        path: str,
        headers: dict[str, str],
        body: bytes,
    ) -> bool:
        """Answer one request."""
        parsed = urlparse(path)
        route = parsed.path

        # The `Host` header is checked first, for every route. A name that
        # resolves to 127.0.0.1 — a rebound DNS name, say — could let a
        # foreign page talk to the core through the owner's own browser.
        if not self._check_host(headers.get("host", "")):
            await _write_json(
                writer,
                HTTPStatus.FORBIDDEN,
                _error("forbidden", "that host is not this server"),
            )
            return False

        # The event stream is checked before the token, because the browser
        # cannot set a header on an `EventSource`. The token goes in the
        # query string there, which is why the stream is the one endpoint
        # that accepts it that way — and why the stream carries no
        # state-changing power beyond what the token already allows.
        if route == "/events":
            token = headers.get(TOKEN_HEADER) or _query_token(parsed.query)
            if not self._check_token(token):
                await _write_json(
                    writer, HTTPStatus.FORBIDDEN, _error("forbidden", "bad token")
                )
                return False
            await self._serve_events(writer)
            return False

        # The static bundle is served without a token. A browser cannot
        # set a header on a page navigation, and the page's own script and
        # stylesheet are subresources it cannot tag either — so demanding a
        # header here would mean the printed URL could never load. The
        # bundle is the app and nothing more: it holds no data and grants
        # no power. Everything it reads is behind the token, below.
        if not route.startswith("/api/"):
            await self._serve_static(writer, route)
            return True

        token = headers.get(TOKEN_HEADER)
        if not self._check_token(token):
            await _write_json(
                writer, HTTPStatus.FORBIDDEN, _error("forbidden", "bad token")
            )
            return True

        await self._serve_api(writer, method, route, body, parsed.query)
        return True

    def _check_host(self, host: str) -> bool:
        """Whether the `Host` header names this server.

        The header must be *exactly* a loopback name, optionally followed
        by a port. A prefix match is not enough: `127.0.0.1:80@evil.com`
        is a legal host value, and taking the part before the last colon
        would call it loopback. An empty header is refused too — every
        browser sends one.
        """
        if not host:
            return False
        if host.startswith("["):
            # An IPv6 literal: the port, if any, follows the bracket.
            end = host.find("]")
            if end == -1:
                return False
            name = host[: end + 1]
            rest = host[end + 1 :]
        else:
            name, separator, port = host.partition(":")
            rest = separator + port if separator else ""
        if rest:
            # Whatever follows the name must be a port and nothing else.
            if not rest.startswith(":"):
                return False
            if not rest[1:].isdigit():
                return False
        return name.lower() in LOOPBACK_HOSTS

    def _check_token(self, token: str | None) -> bool:
        """Whether a token is the one this session generated.

        The comparison is constant-time, so a caller cannot learn the token
        a character at a time by timing the refusals.
        """
        if not token:
            return False
        return secrets.compare_digest(token, self._token)

    # -- the API -----------------------------------------------------------

    async def _serve_api(
        self,
        writer: asyncio.StreamWriter,
        method: str,
        route: str,
        body: bytes,
        query: str = "",
    ) -> None:
        """Answer one API request."""
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError:
            await _write_json(
                writer, HTTPStatus.BAD_REQUEST, _error("bad_request", "invalid JSON")
            )
            return
        if not isinstance(payload, dict):
            await _write_json(
                writer,
                HTTPStatus.BAD_REQUEST,
                _error("bad_request", "the body must be a JSON object"),
            )
            return

        # A GET has no body, so its parameters live in the query string.
        # They are merged into the payload here, once, so every handler
        # reads its parameters the same way — a filter in a query string
        # that never reaches the handler is a filter that silently does
        # nothing.
        for key, values in parse_qs(query).items():
            if values and key not in payload:
                payload[key] = values[0]

        handler = self._route(method, route)
        if handler is None:
            await _write_json(
                writer, HTTPStatus.NOT_FOUND, _error("not_found", "no such endpoint")
            )
            return

        try:
            status, response = handler(payload)
        except _HttpError as exc:
            await _write_json(writer, exc.status, _error(exc.code, exc.message))
            return
        except Exception as exc:
            logger.warning(
                "an API request failed",
                extra={"context": {"route": route, "error": str(exc)}},
            )
            await _write_json(
                writer,
                HTTPStatus.INTERNAL_SERVER_ERROR,
                _error("internal", str(exc)),
            )
            return
        await _write_json(writer, status, response)

    def _route(
        self, method: str, route: str
    ) -> Callable[[dict[str, Any]], tuple[int, dict[str, Any]]] | None:
        """The handler for one route."""
        routes: dict[tuple[str, str], Callable[[dict[str, Any]], tuple[int, dict[str, Any]]]] = {
            ("GET", "/api/snapshot"): self._snapshot,
            ("GET", "/api/health"): self._health,
            ("GET", "/api/settings"): self._get_settings,
            ("PATCH", "/api/settings"): self._patch_settings,
            ("GET", "/api/audit"): self._audit,
            ("GET", "/api/audit/summary"): self._audit_summary,
            ("GET", "/api/runs"): self._runs,
            ("GET", "/api/conversations"): self._conversations,
            ("GET", "/api/memory"): self._memory,
            ("GET", "/api/providers/calls"): self._provider_calls,
            ("POST", "/api/chat"): self._chat,
        }
        if method == "GET" and route.startswith("/api/runs/"):
            return self._with_path(self._one_run, "request_id", route, 1)
        if method == "GET" and route.startswith("/api/providers/calls/"):
            return self._with_path(self._one_provider_call, "request_id", route, 1)
        if method == "POST" and route.startswith("/api/permissions/"):
            return self._with_path(self._answer_permission, "prompt_id", route, 2)
        if method == "GET" and route.startswith("/api/conversations/"):
            return self._with_path(
                self._one_conversation, "conversation_id", route, 1
            )
        if method == "GET" and route.startswith("/api/memory/"):
            return self._with_path(self._one_memory, "item_id", route, 1)
        return routes.get((method, route))

    @staticmethod
    def _with_path(
        handler: Callable[[dict[str, Any]], tuple[int, dict[str, Any]]],
        key: str,
        route: str,
        position: int,
    ) -> Callable[[dict[str, Any]], tuple[int, dict[str, Any]]]:
        """Bind the path's identifier to the handler's payload.

        The identifier is in the path, not in the body: a GET has no body,
        and the browser's URL is the one place the id was ever written
        down. `position` counts from the end of the path, so
        `/api/permissions/p-1/answer` takes the segment before the last.
        """

        def bound(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            segments = route.strip("/").split("/")
            value = unquote(segments[-position]) if len(segments) >= position else ""
            return handler({**payload, key: value})

        return bound

    # -- endpoints ---------------------------------------------------------

    def _snapshot(self, _: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Everything the HUD needs to render cold."""
        context = self._context
        health = self._health_report()
        conversation = self._active_conversation()
        data: dict[str, Any] = {
            "server_time": _now(),
            "health": health,
            "conversation": conversation,
            "permissions": {
                "pending": self._pending_prompts(),
                "recent": self._recent_permissions(),
            },
            "agents": {"recent_runs": self._recent_runs()},
            "memory": {"items": self._memory_items()},
            "voice": self._voice_state(),
            "audit_summary": self._audit_counts(),
            "settings": context.settings.to_dict(),
        }
        return HTTPStatus.OK, {"ok": True, "data": data}

    def _health(self, _: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The core's health report."""
        data = dict(self._health_report())
        data["checked_at"] = _now()
        return HTTPStatus.OK, {"ok": True, "data": data}

    def _health_report(self) -> dict[str, str]:
        """The core's health, as plain strings."""
        if self._context.core is None:
            return {"core": "up"}
        report = self._context.core.health_report()
        return {name: str(value) for name, value in report.items()}

    def _get_settings(self, _: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The current settings."""
        return HTTPStatus.OK, {
            "ok": True,
            "data": self._context.settings.to_dict(),
        }

    def _patch_settings(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Change some settings, and write them back.

        The write goes through the core's own `UserSettings`, so the
        validation and the defaults live in one place and a setting added
        later cannot be silently dropped.
        """
        from ..core.errors import ConfigError

        context = self._context
        try:
            updated = context.settings.replace(payload)
        except ConfigError as exc:
            raise _HttpError(
                HTTPStatus.BAD_REQUEST, "unknown_setting", str(exc)
            ) from exc
        context.settings = updated
        if context.settings_path is not None:
            updated.save(context.settings_path)
        return HTTPStatus.OK, {"ok": True, "data": updated.to_dict()}

    def _audit(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The audit entries, optionally filtered by tool."""
        log = self._context.audit
        if log is None:
            return HTTPStatus.OK, {"ok": True, "data": []}
        tool = payload.get("tool")
        entries = log.for_tool(tool) if tool else log.entries
        return HTTPStatus.OK, {
            "ok": True,
            "data": [entry.to_dict() for entry in entries],
        }

    def _audit_summary(self, _: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """How many decisions of each kind."""
        counts = {"approved": 0, "denied": 0, "auto": 0, "timed_out": 0}
        log = self._context.audit
        if log is not None:
            for decision in log.decisions():
                counts[decision.value] = counts.get(decision.value, 0) + 1
        return HTTPStatus.OK, {"ok": True, "data": counts}

    def _runs(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The runs of this session."""
        return HTTPStatus.OK, {"ok": True, "data": self._recent_runs()}

    def _one_run(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """One run, by its `request_id`."""
        store = self._context.runs
        if store is None:
            raise _HttpError(HTTPStatus.NOT_FOUND, "not_found", "no runs recorded")
        request_id = payload.get("request_id", "")
        history = store.get(request_id)
        if history is None:
            raise _HttpError(
                HTTPStatus.NOT_FOUND, "not_found", f"no run for {request_id!r}"
            )
        return HTTPStatus.OK, {"ok": True, "data": _run_payload(history)}

    def _recent_runs(self) -> list[dict[str, Any]]:
        """The runs, newest last."""
        store = self._context.runs
        if store is None:
            return []
        return [_run_payload(history) for history in store.recent()]

    def _pending_prompts(self) -> list[dict[str, Any]]:
        """The permission questions waiting for an answer."""
        approval = self._context.approval
        if approval is None:
            return []
        return [prompt.to_dict() for prompt in approval.pending.values()]

    def _recent_permissions(self) -> list[dict[str, Any]]:
        """The recent decisions, newest last."""
        log = self._context.audit
        if log is None:
            return []
        return [entry.to_dict() for entry in log.entries[-20:]]

    def _audit_counts(self) -> dict[str, int]:
        """How many decisions of each kind."""
        counts = {"approved": 0, "denied": 0, "auto": 0, "timed_out": 0}
        log = self._context.audit
        if log is not None:
            for decision in log.decisions():
                counts[decision.value] = counts.get(decision.value, 0) + 1
        return counts

    def _memory_items(self) -> list[dict[str, Any]]:
        """The stored memories."""
        manager = self._context.memory
        if manager is None:
            return []
        items = []
        for record in manager.list_all():
            items.append(
                {
                    "id": record.item_id,
                    "content": record.content,
                    "kind": str(record.kind),
                    "created": record.created_at.isoformat(),
                }
            )
        return items

    def _memory(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The stored memories, or a search of them."""
        manager = self._context.memory
        if manager is None:
            return HTTPStatus.OK, {"ok": True, "data": []}
        query = payload.get("q")
        if query:
            scored = manager.search(query)
            return HTTPStatus.OK, {
                "ok": True,
                "data": [
                    {
                        "id": item.record.item_id,
                        "content": item.record.content,
                        "kind": str(item.record.kind),
                        "created": item.record.created_at.isoformat(),
                        "score": item.score,
                    }
                    for item in scored
                ],
            }
        return HTTPStatus.OK, {"ok": True, "data": self._memory_items()}

    def _one_memory(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """One memory, by its id."""
        manager = self._context.memory
        if manager is None:
            raise _HttpError(HTTPStatus.NOT_FOUND, "not_found", "no memory store")
        record = manager.recall(payload.get("item_id", ""))
        if record is None:
            raise _HttpError(HTTPStatus.NOT_FOUND, "not_found", "no such memory")
        return HTTPStatus.OK, {
            "ok": True,
            "data": {
                "id": record.item_id,
                "content": record.content,
                "kind": str(record.kind),
                "created": record.created_at.isoformat(),
            },
        }

    def _conversations(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The conversations."""
        manager = self._context.conversations
        if manager is None:
            return HTTPStatus.OK, {"ok": True, "data": []}
        records = manager.list_conversations()
        return HTTPStatus.OK, {
            "ok": True,
            "data": [
                {
                    "id": record.conversation_id,
                    "title": record.title,
                    "started_at": record.started_at.isoformat(),
                }
                for record in records
            ],
        }

    def _one_conversation(
        self, payload: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        """One conversation's messages."""
        manager = self._context.conversations
        if manager is None:
            raise _HttpError(HTTPStatus.NOT_FOUND, "not_found", "no conversations")
        conversation_id = payload.get("conversation_id", "")
        messages = manager.messages(conversation_id)
        if not messages:
            raise _HttpError(
                HTTPStatus.NOT_FOUND,
                "not_found",
                f"conversation {conversation_id!r} does not exist",
            )
        return HTTPStatus.OK, {
            "ok": True,
            "data": {
                "id": conversation_id,
                "messages": [_message_payload(m) for m in messages],
            },
        }

    def _active_conversation(self) -> dict[str, Any]:
        """The active conversation, as the chat window shows it."""
        manager = self._context.conversations
        if manager is None:
            return {"active_id": None, "title": "", "messages": []}
        record = manager.active
        if record is None:
            return {"active_id": None, "title": "", "messages": []}
        messages = manager.messages(record.conversation_id)
        return {
            "active_id": record.conversation_id,
            "title": record.title,
            "messages": [_message_payload(m) for m in messages],
        }

    def _voice_state(self) -> dict[str, Any]:
        """The voice subsystem's state."""
        voice = self._context.voice
        if voice is None:
            return {"state": "idle", "available": False}
        return {
            "state": getattr(voice, "state", "idle"),
            "available": bool(getattr(voice, "available", False)),
        }

    def _provider_calls(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The provider calls, optionally filtered by request."""
        log = self._context.provider_calls
        if log is None:
            return HTTPStatus.OK, {"ok": True, "data": []}
        request_id = payload.get("request_id")
        if request_id:
            calls = log.for_request(request_id)
            if not calls:
                raise _HttpError(
                    HTTPStatus.NOT_FOUND, "not_found", f"no provider call for {request_id!r}"
                )
            return HTTPStatus.OK, {"ok": True, "data": [call.to_dict() for call in calls]}
        return HTTPStatus.OK, {
            "ok": True,
            "data": [call.to_dict() for call in log.recent()],
        }

    def _one_provider_call(
        self, payload: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        """One provider call, by its `request_id`."""
        log = self._context.provider_calls
        if log is None:
            raise _HttpError(HTTPStatus.NOT_FOUND, "not_found", "no provider calls")
        call = log.get(payload.get("request_id", ""))
        if call is None:
            raise _HttpError(
                HTTPStatus.NOT_FOUND,
                "not_found",
                f"no provider call for {payload.get('request_id', '')!r}",
            )
        return HTTPStatus.OK, {"ok": True, "data": call.to_dict()}

    def _chat(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Send a message.

        The request runs on the core's own path, so it goes through the
        same intelligence layer, the same gate and the same audit log as a
        terminal request. The HTTP response returns immediately with the
        `request_id`; the answer arrives as `text.delta` events on the
        stream.
        """
        intelligence = self._context.intelligence
        if intelligence is None:
            raise _HttpError(
                HTTPStatus.SERVICE_UNAVAILABLE, "unavailable", "no model is configured"
            )
        text = str(payload.get("text", "")).strip()
        if not text:
            raise _HttpError(HTTPStatus.BAD_REQUEST, "bad_request", "the text is empty")

        source = payload.get("source", "text")
        conversation_id = payload.get("conversation_id") or None
        if conversation_id is None:
            # A turn from the browser belongs to a conversation, exactly
            # like a typed one. Without this the request would float free
            # of the transcript, and the owner would lose the exchange.
            record = self._ensure_conversation(source)
            conversation_id = record
        request = Request(
            text=text,
            source=Source(source) if source in set(Source) else Source.TEXT,
            conversation_id=conversation_id,
        )
        # `request.started` is the intelligence's event, not the server's:
        # emitting it here as well would announce every browser turn twice,
        # and a surface that de-duplicates on the announcement would then
        # drop the deltas that follow.
        asyncio.create_task(self._run_request(request))
        return HTTPStatus.OK, {
            "ok": True,
            "data": {
                "request_id": request.request_id,
                "conversation_id": request.conversation_id,
            },
        }

    async def _run_request(self, request: Request) -> None:
        """Run one request, streaming its answer as events.

        The task is fire-and-forget: the HTTP response has already been
        sent, and the answer reaches the surface over the event stream.

        The deltas are **not** re-published here. The intelligence already
        puts them on the bus as it streams, and emitting them a second
        time would deliver every fragment twice.
        """
        intelligence = self._context.intelligence
        assert intelligence is not None
        engine = getattr(intelligence, "engine", None)
        try:
            async for delta in intelligence.stream(request):
                # Drained, not re-emitted: the intelligence owns this event.
                del delta
        except Exception as exc:
            logger.warning(
                "a request failed",
                extra={"context": {"request_id": request.request_id, "error": str(exc)}},
            )
            self._context.bus.emit(
                "text.delta",
                {"delta": f"\n[the request failed: {exc}]"},
                request_id=request.request_id,
            )
        else:
            # The turn is recorded only once the answer has finished, so a
            # failed request leaves no half-written transcript — the same
            # rule the terminal path follows.
            self._record_turn(engine, request)

    def _ensure_conversation(self, source: str) -> str | None:
        """The conversation a browser turn belongs to, or nothing.

        There may be no conversation manager at all — the core can run
        without one — and then the turn simply is not recorded.
        """
        manager = self._context.conversations
        if manager is None:
            return None
        try:
            record = manager.ensure_active(source=source)
        except Exception as exc:
            logger.warning(
                "the conversation could not be opened for the browser turn",
                extra={"context": {"error": str(exc)}},
            )
            return None
        return record.conversation_id

    def _record_turn(self, engine, request: Request) -> None:
        """Write the finished turn into the conversation store.

        The turn is the messages the engine committed for this request. It
        is found by the request id, not by a slice of the shared history:
        the terminal and the HUD talk to the same engine, and a slice taken
        while the other surface is mid-turn would hold that turn's messages
        too.

        The tool messages are in there too, so the transcript reads back
        as the whole run rather than just the answer.
        """
        manager = self._context.conversations
        if manager is None or engine is None:
            return
        turn = getattr(engine, "turn_messages", None)
        messages = (
            turn(request.request_id)
            if turn is not None
            else engine.history
        )
        if not messages:
            return
        try:
            manager.record_turn(messages, request_id=request.request_id)
        except Exception as exc:
            logger.warning(
                "the browser turn could not be recorded",
                extra={
                    "context": {
                        "request_id": request.request_id,
                        "error": str(exc),
                    }
                },
            )

    def _answer_permission(
        self, payload: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        """Answer an outstanding permission question.

        The endpoint can express exactly one thing: approved or denied. It
        has no field for a tier, a timeout, or a preference, so it cannot
        smuggle any of them through. The gate still decides, and still
        records one audit entry.
        """
        approval = self._context.approval
        if approval is None:
            raise _HttpError(
                HTTPStatus.SERVICE_UNAVAILABLE, "unavailable", "no HUD approval prompt"
            )
        decision = payload.get("decision")
        if decision not in ("approved", "denied"):
            raise _HttpError(
                HTTPStatus.BAD_REQUEST,
                "bad_request",
                "the decision must be 'approved' or 'denied'",
            )
        prompt_id = payload.get("prompt_id", "")
        allowed = decision == "approved"
        if not approval.answer(prompt_id, allowed):
            raise _HttpError(
                HTTPStatus.CONFLICT,
                "conflict",
                "that question has already been answered",
            )
        return HTTPStatus.OK, {"ok": True, "data": {"prompt_id": prompt_id, "decision": decision}}

    # -- the event stream --------------------------------------------------

    async def _serve_events(self, writer: asyncio.StreamWriter) -> None:
        """Hold the connection open and write events to it."""
        self._sse_clients.add(writer)
        if self._context.approval is not None:
            self._context.approval.set_healthy(True)
        try:
            # The response head comes first. The HUD reads the stream with
            # `fetch`, and a fetch needs a status line and a content type
            # before it will hand back a body at all.
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/event-stream; charset=utf-8\r\n"
                b"Cache-Control: no-store\r\n"
                b"X-Content-Type-Options: nosniff\r\n"
                b"Connection: keep-alive\r\n"
                b"\r\n"
                b": connected\n\nretry: 2000\n\n"
            )
            await writer.drain()
            while True:
                await asyncio.sleep(1.0)
                # A comment frame keeps the connection alive through a
                # proxy that closes an idle stream.
                writer.write(b": ping\n\n")
                await writer.drain()
        except (ConnectionError, RuntimeError):
            return
        finally:
            self._sse_clients.discard(writer)
            # A disconnect denies every question the HUD was holding: an
            # unanswered question is not consent.
            if self._context.approval is not None and not self._sse_clients:
                self._context.approval.set_healthy(False)
                self._context.approval.deny_all()

    # -- the static bundle -------------------------------------------------

    async def _serve_static(self, writer: asyncio.StreamWriter, route: str) -> None:
        """Serve the built HUD bundle, if there is one."""
        directory = self._context.bundle_dir
        if directory is None or not directory.exists():
            await _write_json(
                writer,
                HTTPStatus.NOT_FOUND,
                _error(
                    "not_found",
                    "the HUD has not been built; run `npm run build` in hud/",
                ),
            )
            return

        relative = route.lstrip("/") or "index.html"
        target = (directory / relative).resolve()
        try:
            target.relative_to(directory.resolve())
        except ValueError:
            # A path that tries to climb out of the bundle directory is
            # refused, not served.
            await _write_json(
                writer, HTTPStatus.FORBIDDEN, _error("forbidden", "no such file")
            )
            return

        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            # A single-page app owns its own routing: an unknown path is
            # the app, not a 404.
            target = directory / "index.html"
            if not target.is_file():
                await _write_json(
                    writer, HTTPStatus.NOT_FOUND, _error("not_found", "no such file")
                )
                return

        content_type, _ = mimetypes.guess_type(str(target))
        if content_type is None:
            content_type = "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript",
            "application/json",
        ):
            content_type = f"{content_type}; charset=utf-8"
        try:
            payload = target.read_bytes()
        except OSError:
            await _write_json(
                writer, HTTPStatus.NOT_FOUND, _error("not_found", "no such file")
            )
            return
        writer.write(
            b"HTTP/1.1 200 OK\r\n"
            + f"Content-Type: {content_type}\r\n".encode("utf-8")
            + f"Content-Length: {len(payload)}\r\n".encode("utf-8")
            + b"Cache-Control: no-store\r\n"
            b"X-Content-Type-Options: nosniff\r\n"
            b"\r\n"
            + payload
        )
        await writer.drain()


class _HttpError(Exception):
    """An API error with a stable code."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _error(code: str, message: str) -> dict[str, Any]:
    """An error body."""
    return {"ok": False, "error": {"code": code, "message": message}}


def _now() -> str:
    """The current time, as text."""
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _message_payload(message) -> dict[str, Any]:
    """A stored message, as the HUD shows it.

    The stored record has no id of its own: the store numbers the
    messages by `sequence`, and the conversation id plus that number is
    what makes a message addressable. The request id is the one the
    message was recorded with — a turn that was never part of a request
    has none, and that is reported as null rather than invented.
    """
    return {
        "id": f"{message.conversation_id}:{message.sequence}",
        "role": str(message.role),
        "content": message.content,
        "timestamp": message.created_at.isoformat(),
        "request_id": message.request_id or None,
    }


def _run_payload(history) -> dict[str, Any]:
    """A run, as plain data."""
    usage = history.usage
    return {
        "request_id": history.request_id,
        "agent": history.agent,
        "model": history.model,
        "answered_by": history.answered_by,
        "seconds": history.seconds,
        "succeeded": history.succeeded,
        "outcome": history.outcome,
        "limit": history.limit,
        "total_tokens": usage.total_tokens if usage else None,
        "prompt_tokens": usage.prompt_tokens if usage else None,
        "completion_tokens": usage.completion_tokens if usage else None,
        "tool_calls": [
            {
                "call_id": record.call_id,
                "tool": record.tool,
                "agent": record.agent,
                "arguments": record.arguments,
                "succeeded": record.succeeded,
                "error": record.error,
                "seconds": record.seconds,
            }
            for record in history.tool_calls
        ],
        "decisions": [
            {
                "tool": decision.tool,
                "tier": decision.tier.value,
                "decision": decision.decision.value,
                "reason": decision.reason,
                "agent": decision.agent,
                "request_id": decision.request_id,
                "prompt_id": decision.prompt_id,
                "timestamp": decision.timestamp.isoformat(),
            }
            for decision in history.decisions
        ],
    }


def _close(writer: asyncio.StreamWriter) -> None:
    """Close a connection, ignoring the error of closing it twice."""
    try:
        writer.close()
    except Exception:
        pass


def _query_token(query: str) -> str:
    """The token from a query string, for the event stream."""
    values = parse_qs(query).get("token", [])
    return values[0] if values else ""


async def _read_request(
    reader: asyncio.StreamReader,
) -> tuple[str, str, dict[str, str], bytes] | None:
    """Read one HTTP request.

    Returns `None` when the connection closed. The parser is deliberately
    minimal: it handles the request line, the headers, and a
    `Content-Length` body, which is what a browser sends.
    """
    try:
        request_line = await reader.readline()
    except (ConnectionError, asyncio.IncompleteReadError):
        return None
    if not request_line:
        return None

    try:
        method, target, _version = request_line.decode("latin-1").split()
    except ValueError:
        return None

    headers: dict[str, str] = {}
    while True:
        line = await reader.readline()
        if not line or line in (b"\r\n", b"\n"):
            break
        try:
            name, _, value = line.decode("latin-1").partition(":")
        except UnicodeDecodeError:
            continue
        headers[name.strip().lower()] = value.strip()

    length = 0
    raw_length = headers.get("content-length")
    if raw_length and raw_length.isdigit():
        length = int(raw_length)
    body = await reader.readexactly(length) if length else b""
    return method.upper(), target, headers, body


async def _write_json(
    writer: asyncio.StreamWriter, status: int, payload: dict[str, Any]
) -> None:
    """Write one JSON response."""
    body = _json_bytes(payload)
    writer.write(
        b"HTTP/1.1 "
        + f"{int(status)} {HTTPStatus(status).phrase}\r\n".encode("utf-8")
        + b"Content-Type: application/json; charset=utf-8\r\n"
        + f"Content-Length: {len(body)}\r\n".encode("utf-8")
        + b"Cache-Control: no-store\r\n"
        b"X-Content-Type-Options: nosniff\r\n"
        b"\r\n"
        + body
    )
    await writer.drain()


__all__ = ["HudContext", "HudServer", "TOKEN_HEADER"]
