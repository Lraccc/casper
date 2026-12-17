"""The `casper` command line entry point.

Two ways in:

* `casper "some question"` — one request, one answer, then exit.
* `casper` — an interactive session that keeps the conversation's context.

The CLI is the interaction layer: it reads input, writes output, and manages
the session. It talks to the Central Intelligence, which coordinates the
conversation engine, the memory service and the model router. The provider
call lives behind the provider boundary — the CLI knows neither the model nor
the vendor.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

from .core.config import SystemConfig, UserSettings, default_data_dir
from .core.credentials import default_store, OmniRouteCredentialStore
from .core.errors import CasperError
from .core.events import EventBus
from .core.lifecycle import Core, Health
from .core.logging import close_handlers, configure_logging, correlated
from .core.models import (
    Message,
    PermissionTier,
    Request,
    Response,
    Role,
    Source,
    new_id,
)

from .core.provider_trace import ProviderCallLog
from .agents.bundles import write_bundles
from .agents.registry import AGENTS_DIRNAME, AgentRegistry, load_agents
from .agents.selection import AgentSelector
from .conversation import ConversationEngine
from .conversations import ConversationManager, ConversationRecord
from .conversations.sqlite_store import SQLiteConversationStore
from .hud import HudContext, HudServer
from .intelligence.central import CentralIntelligence
from .intelligence.registry import (
    Availability,
    CapabilityConfidence,
    ModelEntry,
    ModelRegistry,
)
from .intelligence.router import ModelRouter, RoutingConfig
from .intelligence.tasks import DEFAULT_CATEGORIES
from .memory.policy import detect_request
from .memory.records import MemoryCategory, MemoryRecord
from .memory.service import MemoryManager, MemoryService
from .memory.sqlite_store import SQLiteMemoryStore
from .orchestration.orchestrator import Orchestrator
from .orchestration.runs import RunStore
from .permissions.audit import AuditLog
from .permissions.composite import (
    CompositeApprovalPrompt,
    HudApprovalPrompt,
    TerminalApprovalPrompt,
)
from .permissions.gate import PermissionGate
from .providers.openai_compat import OpenAICompatibleProvider, ProviderSettings
from .providers.search import SEARCH_PROVIDERS, SearchProvider
from .providers.search_usage import USAGE_FILENAME, SearchUsageTracker
from .tools.executor import ToolExecutor
from .tools.files import list_files_tool, read_file_tool, write_file_tool
from .tools.process import process_list_tool
from .tools.registry import ToolRegistry
from .tools.search import web_search_tool
from .tools.system import system_info_tool
from .tools.web import MAX_CONNECT_TIMEOUT_SECONDS, MAX_READ_TIMEOUT_SECONDS, web_fetch_tool

logger = logging.getLogger("casper.cli")

BANNER = "CASPER — personal AI ecosystem"

#: The commands the interactive session understands.
COMMANDS = (
    "/help",
    "/clear",
    "/status",
    "/memory",
    "/conversations",
    "/switch",
    "/new",
    "/models",
    "/route",
    "/model",
    "/agents",
    "/tools",
    "/exit",
)

HELP = """\
Commands:
  /help    show this list
  /clear   forget the conversation so far
  /status  show the provider, model, routing mode and conversation length
  /exit    leave CASPER

Routing:
  /models              show the configured and known models
  /route               explain the routing configuration
  /model <model-id>    use one model for the rest of this session
  /model auto          go back to automatic routing

Agents and tools:
  /agents              show the agents and the tools each one may call
  /tools               show the tools CASPER knows

Memory:
  /memory list                 show every stored memory
  /memory search <query>       show the memories that match a query
  /memory add <text>           store a memory
  /memory delete <id>          remove one memory by id
  /memory clear                remove every memory (asks first)

Conversations:
  /conversations                list the saved conversations
  /switch <id>                  continue an earlier conversation
  /new                          start a fresh conversation
  /conversation search <query>  find conversations by what was said
  /conversation export <id>     print a conversation as plain text

Voice:
  /voice <text>     speak a request through the voice path
  /voice status     show what the voice subsystem is doing
  /voice listen on  keep listening for the wake word
  /voice listen off stop listening for the wake word
  /voice talk       open the microphone once, push-to-talk style

You can also just say "remember that ..." in a conversation.

Anything else is sent to CASPER as a message. Ctrl+C ends the session."""


async def _echo_handler(request: Request) -> Response:
    """Stand-in handler used until a provider is configured.

    It echoes the request so the whole path — config, logging, lifecycle,
    correlation IDs, domain types — is exercised end to end.
    """
    return Response(
        text=f"[echo] {request.text}",
        request_id=request.request_id,
        model="echo",
    )


def _build_provider(config: SystemConfig) -> OpenAICompatibleProvider | None:
    """The configured provider, or `None` if none is configured.

    A missing model means the owner has not set one up yet; the caller falls
    back to the echo handler rather than failing.
    """
    if not config.provider_model:
        return None
    settings = ProviderSettings(
        base_url=config.provider_base_url,
        model=config.provider_model,
        credential_name=config.provider_credential_name,
        timeout_seconds=config.provider_timeout_seconds,
        max_retries=config.provider_max_retries,
    )
    # Use the OmniRoute store when the credential name is the default one;
    # otherwise fall back to the platform default (Keyring on Windows/macOS/Linux).
    if config.provider_credential_name == "omniroute":
        credential_store = OmniRouteCredentialStore()
        name = "OmniRoute"
    else:
        credential_store = default_store()
        name = "openai-compatible"
    return OpenAICompatibleProvider(settings, credential_store, name=name)


def _build_registry(config: SystemConfig, *, default_model: str = "") -> ModelRegistry:
    """The model registry, built from the configuration.

    Every configured model becomes an entry. The capabilities are marked
    **configured**, not verified: the owner says which models serve which
    tasks, and the registry does not claim anything the provider has not
    confirmed. Streaming is the one exception the adapter can vouch for.

    The context window is known only for the default model, because that is
    the only one the configuration can describe. The others stay `None`,
    which means "not known" — and no limit is enforced for them.

    `default_model` is the owner's own choice in the settings. It is
    registered like any other model, so the router can select it.
    """
    registry = ModelRegistry()
    provider = "omniroute" if config.provider_credential_name == "omniroute" else "openai-compatible"
    registry.provider = provider

    default_categories = tuple(DEFAULT_CATEGORIES)
    assignments = dict(config.models)

    if default_model and registry.get(default_model) is None:
        registry.add(
            ModelEntry(
                id=default_model,
                provider=provider,
                display_name=default_model,
                categories=default_categories,
                context_size=config.model_context_size,
                streaming=True,
                availability=Availability.UNKNOWN,
                confidence=CapabilityConfidence.CONFIGURED,
                notes="the owner's default model",
            )
        )

    if config.provider_model:
        registry.add(
            ModelEntry(
                id=config.provider_model,
                provider=provider,
                display_name=config.provider_model,
                categories=default_categories,
                context_size=config.model_context_size,
                streaming=True,
                availability=Availability.UNKNOWN,
                confidence=CapabilityConfidence.CONFIGURED,
                notes="the configured default",
            )
        )

    for category, model_id in assignments.items():
        entry = registry.get(model_id)
        if entry is None:
            registry.add(
                ModelEntry(
                    id=model_id,
                    provider=provider,
                    display_name=model_id,
                    categories=(category,),
                    streaming=True,
                    availability=Availability.UNKNOWN,
                    confidence=CapabilityConfidence.CONFIGURED,
                    notes=f"configured for {category}",
                )
            )
            continue
        # The model already exists — it may serve more than one task.
        registry.update(
            model_id,
            categories=tuple(dict.fromkeys((*entry.categories, category))),
        )
    return registry


def _build_router(
    config: SystemConfig, registry: ModelRegistry, *, default_model: str = ""
) -> ModelRouter:
    """The router, with the configured default and the task assignments.

    A single model is enough: when no `[models]` table is configured, the
    default serves every category and the routing is transparent about it.

    `default_model` is the owner's own choice in the settings, and it wins
    over the configured one. Without this the setting would be validated
    and saved and then read by nothing.
    """
    default = default_model or config.provider_model
    if not default:
        # The owner configured task models but no default; the first
        # assignment is the default, so the router always has one.
        default = next(iter(config.models.values()), "")
    routing = RoutingConfig(default=default, assignments=dict(config.models))
    return ModelRouter(registry, routing)


def _build_agents(data_dir: Path) -> AgentRegistry:
    """The agent registry, loaded from the data directory.

    The built-in bundles are written out the first time, so the owner can
    see what an agent is and change it. A bundle the owner has edited is
    never overwritten.
    """
    directory = data_dir / AGENTS_DIRNAME
    try:
        write_bundles(directory)
    except OSError as exc:
        logger.warning(
            "the agent bundles could not be written",
            extra={"context": {"path": str(directory), "error": str(exc)}},
        )
    return load_agents(directory)


def _build_search_provider(
    config: SystemConfig, tracker: SearchUsageTracker | None = None
) -> SearchProvider | None:
    """The search provider, if one is configured.

    A search provider is optional — the owner may not have a search API key.
    If the provider name is empty, `None` is returned and the web_search
    tool is not registered.
    """
    if not config.search_provider:
        return None
    try:
        if config.search_credential_name == "omniroute":
            credential_store = OmniRouteCredentialStore()
        else:
            credential_store = default_store()
        kwargs: dict[str, object] = {
            "credential_name": config.search_credential_name,
            "timeout_seconds": config.provider_timeout_seconds,
            "usage_tracker": tracker,
        }
        if config.search_base_url:
            kwargs["base_url"] = config.search_base_url
        return SEARCH_PROVIDERS.create(config.search_provider, credential_store, **kwargs)
    except CasperError as exc:
        # A refused endpoint or an unknown provider is a configuration
        # mistake the owner has to see: without the tool, the Research agent
        # silently loses its only capability. It is reported, not hidden.
        logger.warning(
            "search provider could not be created",
            extra={"context": {"provider": config.search_provider, "error": str(exc)}},
        )
        print(f"error: the search backend is not usable: {exc}", file=sys.stderr)
        return None
    except Exception as exc:
        logger.warning(
            "search provider could not be created",
            extra={"context": {"provider": config.search_provider, "error": str(exc)}},
        )
        return None


def _build_tools(
    config: SystemConfig, tracker: SearchUsageTracker | None = None
) -> ToolRegistry:
    """The tool registry, with the tools that exist.

    Milestone 7 ships `read_file`. Milestone 8 adds `web_search` when a
    search provider is configured, `web_fetch` (which needs no backend),
    the file tools `write_file` and `list_files`, and the system tools
    `process_list` and `system_info`.
    """
    registry = ToolRegistry()
    registry.register(read_file_tool())
    registry.register(list_files_tool())
    registry.register(write_file_tool())
    registry.register(process_list_tool())
    registry.register(system_info_tool())

    provider = _build_search_provider(config, tracker)
    if provider is not None:
        registry.register(web_search_tool(provider))

    # The fetch timeouts are bounded by the tool itself: a configured
    # provider timeout may lower them, never raise them.
    connect = min(config.provider_timeout_seconds, MAX_CONNECT_TIMEOUT_SECONDS)
    read = min(config.provider_timeout_seconds, MAX_READ_TIMEOUT_SECONDS)
    registry.register(
        web_fetch_tool(connect_timeout=connect, read_timeout=read)
    )

    return registry


async def _ask_provider(
    provider: OpenAICompatibleProvider,
    request: Request,
    model: str,
    memory: MemoryService | None = None,
    router: ModelRouter | None = None,
) -> Response:
    """Send a request to the provider and collect the streamed answer.

    With a router, the Central Intelligence picks the model; without one, the
    configured model answers directly.
    """
    engine = ConversationEngine(provider, model=model, memory=memory)
    chunks: list[str] = []
    chosen = model

    started = time.monotonic()
    if router is not None:
        intelligence = CentralIntelligence(engine, router)
        async for text in intelligence.stream(request):
            chunks.append(text)
        info = intelligence.last_info
        if info is not None:
            chosen = info.model
    else:
        async for text in engine.respond(request.text):
            chunks.append(text)

    elapsed = time.monotonic() - started
    logger.info(
        "provider call completed",
        extra={
            "context": {
                "request_id": request.request_id,
                "model": chosen,
                "seconds": round(elapsed, 2),
                "characters": sum(len(chunk) for chunk in chunks),
            }
        },
    )
    return Response(
        text="".join(chunks),
        request_id=request.request_id,
        model=chosen,
    )


def _print_banner(provider: OpenAICompatibleProvider | None, model: str) -> None:
    """The session header: who CASPER is and what it is connected to."""
    print("CASPER AI")
    print(f"Status: {'Connected' if provider else 'Not configured'}")
    print(f"Provider: {getattr(provider, 'name', 'none')}")
    print(f"Model: {model or 'none'}")
    print()


def _status_lines(
    provider: OpenAICompatibleProvider | None,
    model: str,
    turns: int,
    memories: int = 0,
    routing_mode: str = "automatic",
    default_model: str = "",
    task_models: dict[str, str] | None = None,
    conversation_id: str = "",
    search_usage: SearchUsageTracker | None = None,
) -> list[str]:
    """The lines `/status` prints."""
    lines = [
        f"Provider: {getattr(provider, 'name', 'none')}",
        f"Default model: {default_model or model or 'none'}",
        f"Routing: {routing_mode}",
        f"Conversation: {turns} message(s) in context",
    ]
    if conversation_id:
        lines.append(f"Conversation id: {conversation_id}")
    lines.append(f"Memory: {memories} stored memory(ies)")
    for category, assigned in sorted((task_models or {}).items()):
        lines.append(f"  {category:<12} -> {assigned}")
    if search_usage is not None:
        lines.append(f"Search credits this session: {search_usage.session.credits}")
        lines.append(
            f"Search credits this month: {search_usage.month_totals().credits}"
        )
    return lines


# --------------------------------------------------------------------------
# routing commands
# --------------------------------------------------------------------------


class _ConsoleApprovalPrompt:
    """Asks the owner, in the terminal, whether a tool may run.

    A timeout is a denial and so is an unreadable terminal: the prompt
    never answers "yes" on the owner's behalf. The critical tier names the
    exact target, because "may I run this?" is not a question an owner can
    answer safely without knowing what "this" is.
    """

    def __init__(self, tier_names: dict[PermissionTier, str] | None = None) -> None:
        self._tier_names = tier_names or {}

    async def ask(self, tool: str, tier: PermissionTier, detail: str) -> bool:
        """Ask, and return whether the owner said yes."""
        label = self._tier_names.get(tier, tier.value)
        print()
        print(f"[permission] the {label} tool {tool!r} wants to run")
        print(f"[permission] target: {detail}")
        try:
            answer = await _read_line("Allow it? Type 'yes' to allow: ")
        except (EOFError, KeyboardInterrupt):
            print()
            return False
        return answer.strip().lower() == "yes"


async def _read_line(prompt: str) -> str:
    """Read one line from the terminal without freezing the event loop.

    `input()` blocks the whole thread, and the terminal shares its thread
    with the HUD server and the event stream. Reading it in a worker
    thread keeps the loop free, so the HUD can answer a request and the
    event stream can deliver a frame while the owner is still deciding
    what to type.

    `KeyboardInterrupt` is raised in the *main* thread by the signal
    handler, so an interrupt at the prompt still stops the session.
    """
    return await asyncio.to_thread(input, prompt)


def _hud_bundle_dir() -> Path | None:
    """Where the built HUD bundle is, if it has been built.

    The bundle is looked for in three places, in order: an explicit
    `CASPER_HUD_DIR`, the repository's `hud/dist`, and the data
    directory's `hud`. No bundle means no HUD — the core still runs, and
    the terminal still asks.
    """
    override = os.environ.get("CASPER_HUD_DIR")
    if override:
        return Path(override)
    repo = Path(__file__).resolve().parent.parent.parent
    bundled = repo / "hud" / "dist"
    if bundled.is_dir():
        return bundled
    return None


def _build_hud(
    *,
    bus: EventBus,
    runs: RunStore,
    provider_calls: ProviderCallLog,
    conversations: ConversationManager | None,
    memory: MemoryService | None,
    core: Core,
    voice: Any,
    settings: UserSettings,
    settings_path: Path | None,
    approval: HudApprovalPrompt,
    port: int,
) -> HudServer:
    """Build the HUD server, bound to the core's own objects."""
    context = HudContext(
        bus=bus,
        audit=None,
        runs=runs,
        provider_calls=provider_calls,
        conversations=conversations,
        memory=memory,
        intelligence=None,
        core=core,
        voice=voice,
        settings=settings,
        settings_path=settings_path,
        approval=approval,
        bundle_dir=_hud_bundle_dir(),
    )
    return HudServer(context, port=port)


def _announce_hud(server: HudServer) -> None:
    """Tell the owner where the HUD is, and how to authenticate to it.

    The token travels in the URL's *fragment*, not its query string. A
    fragment is never sent to the server, so it never lands in the
    server's log; and a browser cannot put a header on a page
    navigation, so this is the only way the printed URL can load at all.
    The page reads the fragment, keeps the token in memory, and clears it
    from the address bar.
    """
    print()
    print(f"[hud] serving at {server.url}")
    print(f"[hud] token: {server.token}")
    print("[hud] open this URL — it carries the token:")
    print(f"[hud] {server.url}#token={server.token}")
    print()


def _build_voice(settings: UserSettings, bus: EventBus) -> Any:
    """Build the voice subsystem, if it is installed.

    The voice subsystem is optional. Without the `[voice]` extra there is
    nothing to build, and CASPER says so rather than failing.
    """
    try:
        from .voice import VoiceSubsystem
    except ImportError as exc:
        logger.warning(
            "the voice subsystem is not installed",
            extra={"context": {"error": str(exc)}},
        )
        print(
            "[voice] the voice subsystem is not installed. "
            "Install it with: pip install -e .[voice]"
        )
        return None
    return VoiceSubsystem(settings=settings, bus=bus)


async def _voice_command(
    voice: Any, arguments: str, *, request_id: str = ""
) -> str:
    """The `/voice` output: run a voice turn, or report the voice state.

    A voice turn is the same request as a typed one, with `Source.VOICE`.
    The subsystem asks Central Intelligence and speaks the answer; the text
    comes back so the terminal shows it too.
    """
    if voice is None:
        return "Voice is not available."
    wanted = arguments.strip()
    if not wanted:
        return f"Voice: {voice.state} (available: {voice.available})"
    if wanted == "status":
        return f"Voice: {voice.state} (available: {voice.available})"
    if wanted == "listen on":
        await voice.set_listening_mode(True)
        return "Voice is listening for the wake word."
    if wanted == "listen off":
        await voice.set_listening_mode(False)
        return "Voice stopped listening."
    if wanted == "talk":
        voice.trigger_push_to_talk()
        return "Push to talk is armed — speak now."

    try:
        answer = await voice.handle_request(wanted, request_id=request_id)
    except Exception as exc:
        return f"error: {exc}"
    return answer.strip() or "(no answer)"


def _agents_command(registry: AgentRegistry | None) -> str:
    """The `/agents` output: every agent and the tools it may call."""
    if registry is None:
        return "Agents are not available."
    agents = registry.all()
    if not agents:
        return "No agents are registered."
    lines = []
    for agent in agents:
        tools = ", ".join(agent.tools) if agent.tools else "(none yet)"
        lines.append(f"  {agent.name:<12} {agent.description or '(no description)'}")
        lines.append(f"               tools: {tools}")
        if agent.model:
            lines.append(f"               model: {agent.model}")
    return "\n".join(lines)


def _tools_command(registry: ToolRegistry | None) -> str:
    """The `/tools` output: every tool CASPER knows."""
    if registry is None:
        return "Tools are not available."
    tools = registry.all()
    if not tools:
        return "No tools are registered."
    return "\n".join(f"  {tool.summary()}" for tool in tools)


def _models_command(router: ModelRouter | None) -> str:
    """The `/models` output: what is configured and what is known."""
    if router is None:
        return "Routing is not available."
    entries = router.registry.all()
    if not entries:
        return "No models are configured."
    lines = []
    for entry in entries:
        marker = " (default)" if entry.id == router.config.default else ""
        lines.append(f"{entry.name}{marker}")
        lines.append(f"    {entry.summary()}")
    return "\n".join(lines)


def _route_command(router: ModelRouter | None, intelligence: CentralIntelligence | None) -> str:
    """The `/route` output: the configuration and the current behaviour."""
    if router is None or intelligence is None:
        return "Routing is not available."
    lines = router.describe()
    override = intelligence.override
    lines.append(
        f"Current mode: {'manual (' + override + ')' if override else 'automatic'}"
    )
    lines.append(
        "Selection order: explicit override, then the task assignment, then"
        " the default. A request with no task match uses the default."
    )
    return "\n".join(lines)


async def _model_command(
    intelligence: CentralIntelligence | None, arguments: str
) -> str:
    """The `/model` output: pin a model for the session, or go back to auto.

    The choice is a session choice. It does not write to the configuration, so
    it does not survive a restart.
    """
    if intelligence is None:
        return "Routing is not available."
    wanted = arguments.strip()
    if not wanted:
        current = intelligence.override or "auto"
        return f"Model: {current} (use /model auto to return to automatic routing)"
    if wanted.lower() == "auto":
        intelligence.set_override(None)
        return "Back to automatic routing."
    try:
        # The provider knows which models it can serve; the registry only
        # knows the ones the configuration names.
        await intelligence.check_override(wanted)
        intelligence.set_override(wanted)
    except CasperError as exc:
        return f"error: {exc}"
    return (
        f"Using {wanted} for the rest of this session. "
        "This does not change the configuration; /model auto returns to routing."
    )


# --------------------------------------------------------------------------
# conversation commands
# --------------------------------------------------------------------------


def _format_conversation(record: ConversationRecord, message_count: int) -> str:
    """One conversation, on one line, with the id the owner needs to switch."""
    title = record.title or "(untitled)"
    marker = " (active)" if record.conversation_id else ""
    return (
        f"[{record.conversation_id}] {title}  "
        f"({record.source}, {message_count} message(s), "
        f"updated {record.updated_at.strftime('%Y-%m-%d %H:%M')}){marker}"
    )


def _conversations_command(manager: ConversationManager | None) -> str:
    """The `/conversations` output: every saved conversation."""
    if manager is None:
        return "Conversation logging is off. Set \"conversation_logging\": true in settings.json."
    records = manager.list_conversations()
    if not records:
        return "No conversations are saved yet."
    lines = []
    for record in records:
        count = len(manager.messages(record.conversation_id))
        active = " (active)" if record.conversation_id == manager.active_id else ""
        title = record.title or "(untitled)"
        lines.append(
            f"[{record.conversation_id}] {title}  "
            f"({record.source}, {count} message(s), "
            f"updated {record.updated_at.strftime('%Y-%m-%d %H:%M')}){active}"
        )
    return "\n".join(lines)


def _conversation_command(
    manager: ConversationManager | None,
    arguments: str,
) -> str | None:
    """Run a `/conversation ...` command. Returns the reply, or `None` if unknown.

    `None` means "not a conversation command"; the caller then falls through
    to the ordinary "unknown command" message.
    """
    if manager is None:
        return "Conversation logging is off. Set \"conversation_logging\": true in settings.json."

    parts = arguments.split(maxsplit=1)
    if not parts:
        return "Usage: /conversation search <query> | export <id>"
    action = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""

    if action == "search":
        if not rest:
            return "Usage: /conversation search <query>"
        matches = manager.search(rest)
        if not matches:
            return f"No conversation matched {rest!r}."
        return "\n".join(
            f"{_format_conversation(match.record, len(manager.messages(match.record.conversation_id)))}"
            f"  ({match.reason()})"
            for match in matches
        )

    if action == "export":
        if not rest:
            return "Usage: /conversation export <id>"
        try:
            return manager.export(rest)
        except CasperError as exc:
            return f"error: {exc}"

    return None


def _switch_command(manager: ConversationManager | None, arguments: str) -> str:
    """The `/switch` output: continue an earlier conversation."""
    if manager is None:
        return "Conversation logging is off. Set \"conversation_logging\": true in settings.json."
    wanted = arguments.strip()
    if not wanted:
        return "Usage: /switch <conversation-id>"
    try:
        record = manager.switch_to(wanted)
    except CasperError as exc:
        return f"error: {exc}"
    count = len(manager.messages(record.conversation_id))
    return (
        f"Switched to [{record.conversation_id}] {record.title or '(untitled)'} "
        f"({count} message(s))."
    )


def _new_command(manager: ConversationManager | None) -> str:
    """The `/new` output: start a fresh conversation."""
    if manager is None:
        return "Conversation logging is off. Set \"conversation_logging\": true in settings.json."
    record = manager.start()
    return f"Started a new conversation [{record.conversation_id}]."


# --------------------------------------------------------------------------
# memory commands
# --------------------------------------------------------------------------


def _format_memory(record: MemoryRecord) -> str:
    """One memory, on one line, with the id the owner needs to delete it."""
    return f"[{record.item_id}] ({record.category}) {record.content}"


async def _memory_command(
    memory: MemoryService | None,
    arguments: str,
) -> str | None:
    """Run a `/memory ...` command. Returns the reply, or `None` if unknown.

    `None` means "not a memory command"; the caller then falls through to the
    ordinary "unknown command" message.

    It is a coroutine because `/memory clear` asks for a confirmation, and
    that read must not block the event loop the HUD shares.
    """
    if memory is None:
        return "Memory is disabled. Set \"memory_enabled\": true in settings.json."

    parts = arguments.split(maxsplit=1)
    if not parts:
        return (
            "Usage: /memory list | search <query> | add <text> | delete <id> | clear"
        )
    action = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""

    if action == "list":
        records = memory.list_all()
        if not records:
            return "No memories are stored."
        return "\n".join(_format_memory(record) for record in records)

    if action == "search":
        if not rest:
            return "Usage: /memory search <query>"
        matches = memory.search(rest)
        if not matches:
            return f"No memory matched {rest!r}."
        return "\n".join(
            f"{_format_memory(item.record)}  (score {item.score:.1f})"
            for item in matches
        )

    if action == "add":
        if not rest:
            return "Usage: /memory add <text>"
        try:
            record = memory.remember(
                rest,
                category=MemoryCategory.GENERAL.value,
                reason="added from the CLI",
            )
        except ValueError as exc:
            return f"error: {exc}"
        return f"Saved to memory [{record.item_id}]: {record.content}"

    if action == "delete":
        if not rest:
            return "Usage: /memory delete <id>"
        if memory.forget(rest):
            return f"Removed memory {rest}."
        return f"No memory with the id {rest!r}."

    if action == "clear":
        count = len(memory.list_all())
        if count == 0:
            return "There is nothing to clear."
        answer = (
            await _read_line(
                f"Remove all {count} stored memory(ies)? Type 'yes' to confirm: "
            )
        ).strip().lower()
        if answer != "yes":
            return "Cancelled. Nothing was removed."
        removed = memory.clear()
        return f"Removed {removed} memory(ies)."

    return None


async def _remember(memory: MemoryService, text: str) -> str:
    """Store an explicitly requested memory and report the outcome.

    The confirmation follows the write: if the store refused it, the owner is
    told that, not that it was saved. This is the CLI's own path — the
    conversation engine has the same operation, and both go through the
    service, so there is one write policy either way.
    """
    request = detect_request(text)
    if request is None or request.is_forget:
        return "That is not a request to remember something."
    try:
        record = memory.remember(
            request.content,
            category=request.category,
            reason="the owner asked CASPER to remember it",
        )
    except (ValueError, CasperError) as exc:
        return f"error: {exc}"
    return (
        f"Saved to memory [{record.item_id}]: {record.content}\n"
        "It will come back in future conversations when it is relevant."
    )


async def _forget(memory: MemoryService, query: str) -> str:
    """Drop the memories matching `query` and report what was removed."""
    matched = memory.search(query)
    if not matched:
        return f"No stored memory matched {query!r}. Nothing was removed."
    removed = [
        item.record for item in matched if memory.forget(item.record.item_id)
    ]
    if not removed:
        return "No stored memory could be removed."
    listed = "\n".join(f"- [{r.item_id}] {r.content}" for r in removed)
    return f"Removed from memory:\n{listed}"


async def _interactive(
    provider: OpenAICompatibleProvider | None,
    model: str,
    memory: MemoryService | None = None,
    router: ModelRouter | None = None,
    conversations: ConversationManager | None = None,
    agents: AgentRegistry | None = None,
    tools: ToolRegistry | None = None,
    project_dir: Path | None = None,
    search_usage: SearchUsageTracker | None = None,
    data_dir: Path | None = None,
    bus: EventBus | None = None,
    runs: RunStore | None = None,
    provider_calls: ProviderCallLog | None = None,
    hud: HudServer | None = None,
    approval: HudApprovalPrompt | None = None,
    settings: UserSettings | None = None,
    settings_path: Path | None = None,
    voice: Any = None,
) -> int:
    """The interactive session: a loop of read, ask, answer.

    A failed turn is reported and the session continues — the conversation is
    not corrupted, because the engine commits nothing until a turn completes.

    **The conversation manager.** When logging is on, the session resumes the
    most recently used conversation, and every completed turn is recorded.
    A turn is recorded only after the answer has finished, so a failed
    request leaves no half-written transcript.

    **The agent path.** When a provider and an agent registry are present,
    the request goes through an agent, which may call tools. Every tool
    call is announced as it happens, and a sensitive or critical call asks
    the owner first.

    **The HUD.** When one is attached, a sensitive or critical question goes
    to the HUD's panel, and the terminal asks only when the HUD is absent or
    unreachable. Exactly one surface is ever asked — never both.
    """
    engine = (
        ConversationEngine(
            provider,
            model=model,
            memory=memory,
            provider_calls=provider_calls,
        )
        if provider is not None
        else None
    )
    orchestrator = None
    selector = None
    audit = AuditLog(path=(data_dir / "audit.jsonl") if data_dir else None)
    if engine is not None and agents is not None and tools is not None:
        # One question goes to exactly one surface. The HUD is preferred
        # when it is attached; the terminal takes over when it is not.
        prompt = CompositeApprovalPrompt(
            hud=approval,
            terminal=TerminalApprovalPrompt(_ConsoleApprovalPrompt().ask),
            publish=(
                None
                if bus is None
                else lambda type_, data, request_id: bus.emit(
                    type_, data, request_id=request_id
                )
            ),
        )
        gate = PermissionGate(prompt, audit=audit, bus=bus)
        # The `network` scope has no directory: a network tool reaches the
        # internet, not the filesystem, and the permission gate is its guard.
        # The `system` scope has no directory either: system tools query the
        # OS directly, and the permission gate is their guard.
        executor = ToolExecutor(
            tools,
            scopes={
                "project": project_dir or Path.cwd(),
                "network": None,
                "system": None,
            },
        )
        orchestrator = Orchestrator(
            provider=engine.provider,
            tools=tools,
            gate=gate,
            executor=executor,
            system_prompt=engine.system_prompt,
            announce=lambda line: print(line, flush=True),
            provider_calls=provider_calls,
            bus=bus,
        )
        selector = AgentSelector(agents)
    intelligence = (
        CentralIntelligence(
            engine,
            router,
            orchestrator=orchestrator,
            selector=selector,
            bus=bus,
            runs=runs,
            provider_calls=provider_calls,
        )
        if engine is not None and router is not None
        else None
    )
    if conversations is not None and engine is not None:
        # Resume the last conversation so a restart continues the thread.
        record = conversations.ensure_active()
        engine.replace_history(conversations.history(record.conversation_id))
    # The HUD reads the same intelligence the terminal does. The reference
    # is filled in here, because the intelligence is built above.
    if hud is not None:
        hud.bind(intelligence=intelligence, audit=audit)
    # The voice subsystem asks the same intelligence. It is given the
    # conversation it belongs to, so a spoken turn lands in the same thread
    # as a typed one.
    if voice is not None:
        voice.bind(
            intelligence=intelligence,
            conversation_id=(
                conversations.active_id if conversations is not None else ""
            )
            or "",
        )
    _print_banner(provider, model)
    if engine is None:
        print("No provider model is configured; CASPER will echo instead.")
        print()

    while True:
        try:
            # A piped line can carry a byte-order mark; it is not whitespace,
            # and it would break both the commands and the memory policy.
            line = (await _read_line("You: ")).lstrip("﻿").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        if not line:
            continue

        if line.startswith("/"):
            if line == "/exit":
                return 0
            if line == "/help":
                print(HELP)
                print()
                continue
            if line == "/clear":
                if engine is not None:
                    engine.clear()
                # The saved transcript is emptied too, or the next session
                # would resume a conversation the owner had just cleared.
                if conversations is not None:
                    conversations.clear()
                print("Conversation cleared.")
                print()
                continue
            if line == "/status":
                turns = len(engine.history) if engine is not None else 0
                memories = len(memory.list_all()) if memory is not None else 0
                override = intelligence.override if intelligence else None
                mode = f"manual ({override})" if override else "automatic"
                for status_line in _status_lines(
                    provider,
                    model,
                    turns,
                    memories,
                    mode,
                    router.config.default if router else "",
                    router.config.assignments if router else {},
                    conversations.active_id if conversations else "",
                    search_usage,
                ):
                    print(status_line)
                print()
                continue
            if line == "/models":
                print(_models_command(router))
                print()
                continue
            if line == "/route":
                print(_route_command(router, intelligence))
                print()
                continue
            if line == "/model" or line.startswith("/model "):
                print(
                    await _model_command(
                        intelligence, line[len("/model") :].strip()
                    )
                )
                print()
                continue
            if line == "/agents":
                print(_agents_command(agents))
                print()
                continue
            if line == "/tools":
                print(_tools_command(tools))
                print()
                continue
            if line == "/memory" or line.startswith("/memory "):
                print(await _memory_command(memory, line[len("/memory") :].strip()))
                print()
                continue
            if line == "/conversations":
                print(_conversations_command(conversations))
                print()
                continue
            if line == "/voice" or line.startswith("/voice "):
                arguments = line[len("/voice") :].strip()
                request_id = new_id()
                print(await _voice_command(voice, arguments, request_id=request_id))
                # A spoken turn is part of the conversation, exactly like a
                # typed one: the transcript reads back as the whole run.
                if conversations is not None and engine is not None:
                    conversations.record_turn(
                        engine.turn_messages(request_id), request_id=request_id
                    )
                print()
                continue
            if line == "/conversation" or line.startswith("/conversation "):
                print(
                    _conversation_command(
                        conversations, line[len("/conversation") :].strip()
                    )
                )
                print()
                continue
            if line == "/switch" or line.startswith("/switch "):
                reply = _switch_command(conversations, line[len("/switch") :].strip())
                print(reply)
                # A successful switch replaces the engine's history with the
                # other conversation's, so the two never interleave.
                if conversations is not None and engine is not None:
                    active = conversations.active_id
                    if active is not None and not reply.startswith("error:"):
                        engine.replace_history(conversations.history(active))
                print()
                continue
            if line == "/new":
                print(_new_command(conversations))
                if engine is not None:
                    engine.clear()
                print()
                continue
            print(f"Unknown command {line!r}. Try /help.")
            print()
            continue

        request = Request(text=line, source=Source.TEXT)
        with correlated(request.request_id):
            printed = False
            try:
                # An explicit memory request is handled locally, so the answer
                # can only claim a save once the store has accepted it — and it
                # needs no model to do it.
                memory_request = detect_request(line) if memory is not None else None
                if memory_request is not None and not memory_request.is_forget:
                    reply = await _remember(memory, line)
                    print(f"CASPER: {reply}")
                    # The exchange is part of the conversation even though no
                    # model was involved, so it belongs in the transcript.
                    if conversations is not None:
                        conversations.record_turn(
                            [
                                Message(role=Role.USER, content=line),
                                Message(role=Role.ASSISTANT, content=reply),
                            ],
                            request_id=request.request_id,
                        )
                    continue
                if memory_request is not None and memory_request.is_forget:
                    reply = await _forget(memory, memory_request.content)
                    print(f"CASPER: {reply}")
                    if conversations is not None:
                        conversations.record_turn(
                            [
                                Message(role=Role.USER, content=line),
                                Message(role=Role.ASSISTANT, content=reply),
                            ],
                            request_id=request.request_id,
                        )
                    continue

                if engine is None:
                    response = await _echo_handler(request)
                    print(f"CASPER: {response.text}")
                    continue

                print("CASPER: ", end="", flush=True)
                started = time.monotonic()
                characters = 0
                if intelligence is not None:
                    # The router picks the model; the engine streams the answer.
                    async for text in intelligence.stream(request):
                        printed = True
                        characters += len(text)
                        print(text, end="", flush=True)
                    chosen = (
                        intelligence.last_info.model
                        if intelligence.last_info
                        else model
                    )
                else:
                    async for text in engine.respond(
                        line, request_id=request.request_id
                    ):
                        printed = True
                        characters += len(text)
                        print(text, end="", flush=True)
                    chosen = model
                print()
                # The turn is recorded only now that the answer has finished.
                # A failed request leaves no half-written transcript. The
                # agent path's turn includes the tool messages, so the
                # transcript reads back as the whole run.
                if conversations is not None:
                    conversations.record_turn(
                        engine.turn_messages(request.request_id),
                        request_id=request.request_id,
                    )
                logger.info(
                    "conversation turn completed",
                    extra={
                        "context": {
                            "request_id": request.request_id,
                            "model": chosen,
                            "seconds": round(time.monotonic() - started, 2),
                            "characters": characters,
                        }
                    },
                )
            except Exception as exc:
                # The engine committed nothing, so the next turn still sees a
                # consistent conversation.
                print()
                if printed:
                    print("error: the answer above is incomplete", file=sys.stderr)
                print(f"error: {exc}", file=sys.stderr)


def _configure_console() -> None:
    """Make the console able to print any character the model produces.

    The Windows console defaults to a legacy code page (cp1252), and a model
    answer containing a curly apostrophe or an em dash would otherwise raise
    `UnicodeEncodeError` mid-stream — crashing a turn that had otherwise
    succeeded. Undecodable characters are replaced rather than fatal.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):  # pragma: no cover - depends on the stream
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="casper", description=BANNER)
    parser.add_argument(
        "request",
        nargs="*",
        help="text to send to CASPER; omit for an interactive session",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="path to the system config file (TOML)",
    )
    parser.add_argument(
        "--settings",
        type=Path,
        default=None,
        help="path to the user settings file (JSON)",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="directory for logs, settings and local data",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="print the health of every subsystem and exit",
    )
    parser.add_argument(
        "--log-level",
        default=None,
        choices=("debug", "info", "warning", "error"),
        help="override the configured log level",
    )
    parser.add_argument(
        "--hud",
        action="store_true",
        help="serve the HUD on 127.0.0.1 and open it in a browser",
    )
    parser.add_argument(
        "--hud-port",
        type=int,
        default=8765,
        help="the port the HUD is served on (default: 8765)",
    )
    parser.add_argument(
        "--voice",
        action="store_true",
        help="start the voice subsystem (needs the [voice] extra and voice_enabled)",
    )
    return parser


async def run(args: argparse.Namespace) -> int:
    config = SystemConfig.load(args.config)
    settings = UserSettings.load(args.settings)
    # The path the settings were read from, so a change made in the HUD is
    # written back to the same file. Without this the HUD's settings would
    # be shown as applied and then lost at the next start.
    settings_path = Path(args.settings) if args.settings else default_data_dir() / "settings.json"

    data_dir = Path(args.data_dir or config.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    level = args.log_level or config.log_level
    configure_logging(
        level,
        log_file=(data_dir / "casper.log") if config.log_to_file else None,
        max_bytes=config.log_file_max_bytes,
        backup_count=config.log_backup_count,
    )
    logger.info(
        "casper starting",
        extra={"context": {"data_dir": str(data_dir), "log_level": level}},
    )

    store: SQLiteMemoryStore | None = None
    conversation_store: SQLiteConversationStore | None = None
    bus = EventBus()
    core = Core(bus=bus)
    runs = RunStore()
    provider_calls = ProviderCallLog()
    hud_server: HudServer | None = None
    voice_subsystem: Any = None

    # The voice subsystem is optional and off by default. Without the
    # `[voice]` extra it simply is not there, and CASPER works exactly as
    # it did before. It is registered before the core starts, because a
    # subsystem cannot be registered after startup.
    if args.voice and settings.voice_enabled:
        voice_subsystem = _build_voice(settings, bus)
        if voice_subsystem is not None:
            core.register(voice_subsystem, priority=50)

    try:
        await core.start()

        if args.status:
            for name, health in core.health_report().items():
                print(f"{name:<20} {health}")
            return 0

        provider = _build_provider(config)

        memory: MemoryService | None = None
        if settings.memory_enabled:
            store = SQLiteMemoryStore(data_dir / "memory.db")
            memory = MemoryManager(store)

        # The conversation store is a separate file from the memory store:
        # one holds what was said, the other what is known.
        conversations: ConversationManager | None = None
        if settings.conversation_logging:
            conversation_store = SQLiteConversationStore(data_dir / "conversations.db")
            conversations = ConversationManager(conversation_store)

        registry = _build_registry(config, default_model=settings.default_model or "")
        router = (
            _build_router(
                config, registry, default_model=settings.default_model or ""
            )
            if config.provider_model
            else None
        )

        # The agents and the tools. The agent bundles are written out on
        # first run so the owner can see what an agent is and change it; the
        # tool registry holds the tools that exist.
        agents = _build_agents(data_dir)
        # The search credits CASPER has observed: this session, and this
        # month. The file lives beside the other local state.
        search_usage = SearchUsageTracker(data_dir / USAGE_FILENAME)
        tools = _build_tools(config, search_usage)

        # The HUD's approval prompt. It is created whether or not the HUD
        # is served, so the terminal keeps working either way.
        approval = HudApprovalPrompt(
            lambda type_, data, request_id: bus.emit(
                type_, data, request_id=request_id
            )
        )

        text = " ".join(args.request).strip()
        if not text:
            if args.hud:
                hud_server = _build_hud(
                    bus=bus,
                    runs=runs,
                    provider_calls=provider_calls,
                    conversations=conversations,
                    memory=memory,
                    core=core,
                    voice=voice_subsystem,
                    settings=settings,
                    settings_path=settings_path,
                    approval=approval,
                    port=args.hud_port,
                )
                await hud_server.start()
                _announce_hud(hud_server)
            if voice_subsystem is not None:
                await voice_subsystem.start()
            return await _interactive(
                provider,
                config.provider_model,
                memory,
                router,
                conversations,
                agents,
                tools,
                Path.cwd(),
                search_usage,
                data_dir,
                bus=bus,
                runs=runs,
                provider_calls=provider_calls,
                hud=hud_server,
                approval=approval,
                settings=settings,
                settings_path=settings_path,
                voice=voice_subsystem,
            )

        request = Request(text=text, source=Source.TEXT)
        with correlated(request.request_id):
            if provider is None:
                response = await _echo_handler(request)
            else:
                response = await _ask_provider(
                    provider, request, config.provider_model, memory, router
                )
            print(response.text)
            logger.info(
                "request handled",
                extra={
                    "context": {
                        "request_id": request.request_id,
                        "model": response.model,
                    }
                },
            )
        return 0
    finally:
        if hud_server is not None:
            await hud_server.stop()
        await core.stop()
        bus.close()
        if store is not None:
            store.close()
        if conversation_store is not None:
            conversation_store.close()
        logger.info("casper stopped")
        # The log file stays locked on Windows until its handler is closed.
        close_handlers(logging.getLogger("casper"))


def main(argv: list[str] | None = None) -> int:
    _configure_console()
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run(args))
    except CasperError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
