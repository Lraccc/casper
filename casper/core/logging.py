"""Structured logging with correlation IDs and secret redaction.

Two things ARCHITECTURE.md §3.18 insists on:

* every log line carries a correlation ID, so one request can be traced from
  wake event to final response;
* credentials and sensitive values never reach the log.

Redaction happens at the logging boundary, not at each call site: a secret is
registered once when it is read, and the formatter masks every occurrence.
"""

from __future__ import annotations

import contextvars
import json
import logging
import logging.handlers
from pathlib import Path
from typing import Any, Iterator
from contextlib import contextmanager

correlation_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "casper_correlation_id", default="-"
)

#: Secrets registered here are masked in every log record.
_SECRETS: set[str] = set()

#: Values whose content is masked regardless of what they are.
#:
#: `content` is here because it is the name a tool's payload travels under:
#: the content a file is written with is the file itself, and the records
#: are plaintext at rest.
_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "authorization",
        "auth_token",
        "content",
        "credential",
        "password",
        "secret",
        "token",
    }
)

MASK = "***REDACTED***"


def register_secret(secret: str | None) -> None:
    """Mask a secret value in all future log output.

    Short values are ignored: masking a 3-character string would mangle
    unrelated text without protecting anything meaningful.
    """
    if secret and len(secret) >= 6:
        _SECRETS.add(secret)


def clear_secrets() -> None:
    """Forget every registered secret. Used by tests."""
    _SECRETS.clear()


def mask_secrets(value: str) -> str:
    """Mask every registered secret's value in a string.

    The value-based half of `redact`, on its own. A surface that wants to
    show a message body — the provider-call projection — needs this without
    the key-based half, which masks the whole of any `content` field.
    """
    for secret in _SECRETS:
        if secret in value:
            value = value.replace(secret, MASK)
    return value


def redact(value: Any) -> Any:
    """Mask secrets and sensitive keys anywhere in a payload."""
    if isinstance(value, str):
        return mask_secrets(value)
    if isinstance(value, dict):
        redacted = {}
        for key, item in value.items():
            if isinstance(key, str) and key.lower() in _SENSITIVE_KEYS:
                redacted[key] = MASK
            else:
                redacted[key] = redact(item)
        return redacted
    if isinstance(value, (list, tuple)):
        return type(value)(redact(item) for item in value)
    return value


@contextmanager
def correlated(cid: str) -> Iterator[str]:
    """Bind a correlation ID to every log line emitted inside the block."""
    token = correlation_id.set(cid)
    try:
        yield cid
    finally:
        correlation_id.reset(token)


class JsonFormatter(logging.Formatter):
    """Render records as one JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "correlation_id": correlation_id.get(),
            "message": record.getMessage(),
        }
        extras = getattr(record, "context", None)
        if extras:
            payload["context"] = redact(extras)
        if record.exc_info:
            payload["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(redact(payload), ensure_ascii=False)


def configure_logging(
    level: str = "info",
    *,
    log_file: Path | None = None,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 3,
    stream: Any = None,
) -> logging.Logger:
    """Set up the root CASPER logger.

    Called once at startup. Returns the root logger so callers can log the
    resulting configuration.
    """
    logger = logging.getLogger("casper")
    logger.setLevel(level.upper())
    close_handlers(logger)
    logger.propagate = False

    formatter = JsonFormatter()
    console = logging.StreamHandler(stream)
    console.setFormatter(formatter)
    logger.addHandler(console)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        rotating = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
        )
        rotating.setFormatter(formatter)
        logger.addHandler(rotating)

    return logger


def close_handlers(logger: logging.Logger) -> None:
    """Close and remove a logger's handlers.

    Without this, a rotating file handler keeps the log file open: on
    Windows the file stays locked after CASPER exits, and a second
    `configure_logging` call leaks the previous handle.
    """
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


__all__ = [
    "JsonFormatter",
    "MASK",
    "clear_secrets",
    "close_handlers",
    "configure_logging",
    "correlated",
    "correlation_id",
    "mask_secrets",
    "redact",
    "register_secret",
]
