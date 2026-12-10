"""The `casper` command line entry point.

The first end-to-end path through CASPER: start the core, report status, take a
text request, shut down cleanly. No model and no voice yet — those arrive in
Phase 2 and Phase 5.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from .core.config import SystemConfig, UserSettings, default_data_dir
from .core.errors import CasperError
from .core.lifecycle import Core, Health
from .core.logging import configure_logging, correlated
from .core.models import Request, Response, Source

logger = logging.getLogger("casper.cli")

BANNER = "CASPER — personal AI ecosystem"


async def _echo_handler(request: Request) -> Response:
    """Stand-in handler until Phase 2's Central Intelligence exists.

    It echoes the request so the whole path — config, logging, lifecycle,
    correlation IDs, domain types — is exercised end to end.
    """
    return Response(
        text=f"[echo] {request.text}",
        request_id=request.request_id,
        model="echo",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="casper", description=BANNER)
    parser.add_argument(
        "request",
        nargs="*",
        help="text to send to CASPER; omit for an interactive prompt",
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

        text = " ".join(args.request).strip()
        if not text:
            text = input("casper> ").strip()
        if not text:
            return 0

        request = Request(text=text, source=Source.TEXT)
        with correlated(request.request_id):
            response = await _echo_handler(request)
            print(response.text)
            logger.info(
                "request handled",
                extra={"context": {"request_id": request.request_id, "model": "echo"}},
            )
        return 0
    finally:
        await core.stop()
        logger.info("casper stopped")


def main(argv: list[str] | None = None) -> int:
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
