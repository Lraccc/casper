"""Credential storage in the OS credential store.

Per ARCHITECTURE.md §3.17: provider API keys are stored in the operating
system's credential manager — never in a config file, never in a log, never in
a repository, never as a command-line argument.

On Windows that is Credential Manager, reached through the `keyring` package.
`keyring` is an optional dependency: if it is not installed, this module still
imports and the rest of CASPER still runs, but credential operations raise a
clear `CredentialError` instead of failing at import time.
"""

from __future__ import annotations

import sys
from typing import Protocol

from .errors import CredentialError

SERVICE_NAME = "CASPER"


class CredentialStore(Protocol):
    """Stores and retrieves secrets by name."""

    def set(self, name: str, secret: str) -> None: ...

    def get(self, name: str) -> str | None: ...

    def delete(self, name: str) -> bool: ...

    def list_names(self) -> list[str]: ...


class KeyringCredentialStore:
    """Credential store backed by the OS keychain.

    Uses `keyring` if it is installed. The backend is resolved once at
    construction so a missing backend fails loudly at the point of use.
    """

    def __init__(self, service: str = SERVICE_NAME) -> None:
        try:
            import keyring  # noqa: PLC0415 - optional dependency, resolved at runtime
        except ImportError as exc:  # pragma: no cover - depends on install
            raise CredentialError(
                "the 'keyring' package is required for credential storage",
                hint="pip install keyring",
            ) from exc
        self._keyring = keyring
        self._service = service

    def set(self, name: str, secret: str) -> None:
        try:
            self._keyring.set_password(self._service, name, secret)
        except Exception as exc:
            raise CredentialError(f"could not store credential {name!r}: {exc}") from exc

    def get(self, name: str) -> str | None:
        try:
            return self._keyring.get_password(self._service, name)
        except Exception as exc:
            raise CredentialError(f"could not read credential {name!r}: {exc}") from exc

    def delete(self, name: str) -> bool:
        try:
            self._keyring.delete_password(self._service, name)
            return True
        except self._keyring.errors.PasswordDeleteError:
            return False
        except Exception as exc:
            raise CredentialError(f"could not delete credential {name!r}: {exc}") from exc

    def list_names(self) -> list[str]:
        """List credential names.

        `keyring` exposes no portable enumeration API, so this returns an empty
        list rather than a guess. The Phase 7 provider manager will track the
        names it created in the settings file instead.
        """
        return []


class InMemoryCredentialStore:
    """Credential store that keeps secrets in memory only.

    Used by tests, and by `--no-credential-store` runs where the owner does not
    want anything persisted.
    """

    def __init__(self) -> None:
        self._secrets: dict[str, str] = {}

    def set(self, name: str, secret: str) -> None:
        self._secrets[name] = secret

    def get(self, name: str) -> str | None:
        return self._secrets.get(name)

    def delete(self, name: str) -> bool:
        return self._secrets.pop(name, None) is not None

    def list_names(self) -> list[str]:
        return sorted(self._secrets)


def default_store() -> CredentialStore:
    """The credential store to use on this platform."""
    if sys.platform == "win32":
        return KeyringCredentialStore()
    return KeyringCredentialStore()


__all__ = [
    "CredentialStore",
    "InMemoryCredentialStore",
    "KeyringCredentialStore",
    "SERVICE_NAME",
    "default_store",
]
