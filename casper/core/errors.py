"""The error taxonomy.

Every error CASPER raises deliberately derives from `CasperError`, so a caller
can catch the whole family with one `except`. Errors carry an optional `hint`:
the "next step" that ARCHITECTURE.md §7 requires alongside the cause.
"""

from __future__ import annotations


class CasperError(Exception):
    """Base class for every deliberate CASPER error.

    `hint` carries the next step for the user; it is appended to the message so
    it survives anywhere the exception is merely logged.
    """

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.hint = hint

    def __str__(self) -> str:
        base = super().__str__()
        return f"{base} ({self.hint})" if self.hint else base


class ConfigError(CasperError):
    """Configuration or settings are missing, malformed or invalid."""


class CredentialError(CasperError):
    """The OS credential store could not be read or written."""


class StorageError(CasperError):
    """Persistent storage could not be read or written."""


class LifecycleError(CasperError):
    """A subsystem failed during startup or shutdown."""


class ProviderError(CasperError):
    """Base class for AI provider failures.

    Providers translate their own failures into this taxonomy so that the model
    router can reason about fallback without matching on provider-specific text.
    """


class ContextLimitError(CasperError):
    """A request does not fit in the model's context window.

    Raised rather than truncating a request into something the owner did not
    ask for: the system prompt and the relevant memory are preserved, and the
    oldest turns are the ones that go.
    """


class AuthError(ProviderError):
    """The provider rejected our credentials."""


class RateLimitedError(ProviderError):
    """The provider is rate limiting us."""


class ProviderTimeoutError(ProviderError):
    """The provider did not answer in time."""


class RefusedError(ProviderError):
    """The model declined the request.

    A refusal is an answer, not a failure: it must never trigger an automatic
    fallback to a different model.
    """


class UnavailableError(ProviderError):
    """The provider is unreachable."""


class ToolError(CasperError):
    """A tool could not be executed."""


class PermissionDeniedError(ToolError):
    """A tool call was refused by the permission gate."""


__all__ = [
    "AuthError",
    "CasperError",
    "ConfigError",
    "ContextLimitError",
    "CredentialError",
    "LifecycleError",
    "PermissionDeniedError",
    "ProviderError",
    "ProviderTimeoutError",
    "RateLimitedError",
    "RefusedError",
    "StorageError",
    "ToolError",
    "UnavailableError",
]
