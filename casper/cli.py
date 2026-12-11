"""The `casper` command line entry point.

Two ways in:

* `casper "some question"` — one request, one answer, then exit.
* `casper` — an interactive session that keeps the conversation's context.

The CLI is the interaction layer: it reads input, writes output, and manages
the session. The conversation lives in `casper.conversation`, and the provider
call lives behind the provider boundary — the CLI knows neither the model nor
the vendor.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from pathlib import Path

from .core.config import SystemConfig, UserSettings, default_data_dir
from .core.credentials import default_store, OmniRouteCredentialStore
from .core.errors import CasperError
from .core.lifecycle import Core, Health
from .core.logging import configure_logging, correlated
from .core.models import Request, Response, Source
from .conversation import ConversationEngine
from .providers.openai_compat import OpenAICompatibleProvider, ProviderSettings

logger = logging.getLogger("casper.cli")

BANNER = "CASPER — personal AI ecosystem"

#: The commands the interactive session understands.
COMMANDS = ("/help", "/clear", "/status", "/exit")

HELP = """\
Commands:
  /help    show this list
  /clear   forget the conversation so far
  /status  show the provider, model and conversation length
  /exit    leave CASPER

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


async def _ask_provider(
    provider: OpenAICompatibleProvider, request: Request, model: str
) -> Response:
    """Send a request to the provider and collect the streamed answer."""
    engine = ConversationEngine(provider, model=model)
    chunks: list[str] = []

    started = time.monotonic()
    async for text in engine.respond(request.text):
        chunks.append(text)

    elapsed = time.monotonic() - started
    logger.info(
        "provider call completed",
        extra={
            "context": {
                "request_id": request.request_id,
                "model": model,
                "seconds": round(elapsed, 2),
                "characters": sum(len(chunk) for chunk in chunks),
            }
        },
    )
    return Response(
        text="".join(chunks),
        request_id=request.request_id,
        model=model,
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
) -> list[str]:
    """The lines `/status` prints."""
    return [
        f"Provider: {getattr(provider, 'name', 'none')}",
        f"Model: {model or 'none'}",
        f"Conversation: {turns} message(s) in context",
    ]


async def _interactive(
    provider: OpenAICompatibleProvider | None,
    model: str,
) -> int:
    """The interactive session: a loop of read, ask, answer.

    A failed turn is reported and the session continues — the conversation is
    not corrupted, because the engine commits nothing until a turn completes.
    """
    engine = (
        ConversationEngine(provider, model=model) if provider is not None else None
    )
    _print_banner(provider, model)
    if engine is None:
        print("No provider model is configured; CASPER will echo instead.")
        print()

    while True:
        try:
            line = input("You: ").strip()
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
                print("Conversation cleared.")
                print()
                continue
            if line == "/status":
                turns = len(engine.history) if engine is not None else 0
                for status_line in _status_lines(provider, model, turns):
                    print(status_line)
                print()
                continue
            print(f"Unknown command {line!r}. Try /help.")
            print()
            continue

        request = Request(text=line, source=Source.TEXT)
        with correlated(request.request_id):
            printed = False
            try:
                if engine is None:
                    response = await _echo_handler(request)
                    print(f"CASPER: {response.text}")
                    continue
                print("CASPER: ", end="", flush=True)
                started = time.monotonic()
                characters = 0
                async for text in engine.respond(line):
                    printed = True
                    characters += len(text)
                    print(text, end="", flush=True)
                print()
                logger.info(
                    "conversation turn completed",
                    extra={
                        "context": {
                            "request_id": request.request_id,
                            "model": model,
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
    return parser


async def run(args: argparse.Namespace) -> int:
    config = SystemConfig.load(args.config)
    settings = UserSettings.load(args.settings)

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

    core = Core()
    try:
        await core.start()

        if args.status:
            for name, health in core.health_report().items():
                print(f"{name:<20} {health}")
            return 0

        provider = _build_provider(config)

        text = " ".join(args.request).strip()
        if not text:
            return await _interactive(provider, config.provider_model)

        request = Request(text=text, source=Source.TEXT)
        with correlated(request.request_id):
            if provider is None:
                response = await _echo_handler(request)
            else:
                response = await _ask_provider(
                    provider, request, config.provider_model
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
        await core.stop()
        logger.info("casper stopped")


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
