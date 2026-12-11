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

import json
import sys
from typing import Protocol

from .errors import CredentialError
from .logging import register_secret

SERVICE_NAME = "CASPER"

#: The keychain service OmniRoute's CLI writes its context credentials under.
OMNIROUTE_SERVICE = "omniroute-cli"

#: WinError ERROR_NOT_FOUND — the credential manager holds no such entry.
ERROR_NOT_FOUND = 1168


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


class OmniRouteCredentialStore:
    """Reads the credential OmniRoute's CLI already keeps in the OS keychain.

    OmniRoute's CLI stores each context credential with `keytar`, whose Win32
    backend writes a generic credential whose **target name** is
    `service + "/" + account` and whose blob is the raw UTF-8 bytes of a JSON
    document. Python's `keyring` cannot read that entry: it looks the target
    up under a different name and decodes the blob as UTF-16, which silently
    corrupts the value. This store therefore talks to the credential manager
    directly, using the target name keytar actually wrote.

    The credential is read-only: CASPER never rewrites OmniRoute's entry, so
    a key OmniRoute rotates is picked up here on the next read.

    Only the API key is ever returned. The surrounding JSON — which may carry
    other fields — is parsed and discarded.

    The credential manager is reached through `win32ctypes`, which `keyring`
    already depends on for its own Windows backend, so this adds no dependency.
    """

    def __init__(self, context: str = "worker") -> None:
        if sys.platform != "win32":
            raise CredentialError(
                "the OmniRoute credential store is only available on Windows",
                hint="on other platforms, add the credential to the OS keychain yourself",
            )
        self._service = OMNIROUTE_SERVICE
        self._account = f"{OMNIROUTE_SERVICE}:context:{context}"
        self._target = f"{self._service}/{self._account}"

    def _read_blob(self) -> bytes | None:
        """The raw credential blob, or `None` when the entry does not exist."""
        try:
            from win32ctypes.pywin32 import win32cred  # noqa: PLC0415
        except ImportError as exc:  # pragma: no cover - depends on install
            raise CredentialError(
                "the 'pywin32-ctypes' package is required to read OmniRoute's credential",
                hint="pip install pywin32-ctypes",
            ) from exc

        try:
            cred = win32cred.CredRead(
                Type=win32cred.CRED_TYPE_GENERIC, TargetName=self._target
            )
        except Exception as exc:
            if getattr(exc, "winerror", None) == ERROR_NOT_FOUND:
                return None
            raise CredentialError(
                f"could not read the OmniRoute credential {self._target!r}: {exc}"
            ) from exc
        return cred["CredentialBlob"]

    def get(self, name: str) -> str | None:
        """The API key from OmniRoute's credential, or `None` if there is none.

        `name` is accepted to satisfy the `CredentialStore` protocol; this
        store holds exactly one credential, so any name resolves to it.
        """
        blob = self._read_blob()
        if blob is None:
            return None
        # keytar writes the blob as raw UTF-8 bytes.
        try:
            text = blob.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CredentialError(
                f"the OmniRoute credential {self._target!r} is not valid UTF-8",
                hint="re-create the credential with `omniroute contexts add`",
            ) from exc
        try:
            document = json.loads(text)
        except json.JSONDecodeError as exc:
            raise CredentialError(
                f"the OmniRoute credential {self._target!r} is not valid JSON",
                hint="re-create the credential with `omniroute contexts add`",
            ) from exc
        if not isinstance(document, dict):
            raise CredentialError(
                f"the OmniRoute credential {self._target!r} is not a JSON object",
                hint="re-create the credential with `omniroute contexts add`",
            )
        key = document.get("apiKey")
        if not isinstance(key, str) or not key:
            raise CredentialError(
                f"the OmniRoute credential {self._target!r} holds no API key",
                hint="re-create the credential with `omniroute contexts add`",
            )
        register_secret(key)
        return key

    def set(self, name: str, secret: str) -> None:
        raise CredentialError(
            "the OmniRoute credential store is read-only",
            hint="manage the credential with `omniroute contexts`",
        )

    def delete(self, name: str) -> bool:
        raise CredentialError(
            "the OmniRoute credential store is read-only",
            hint="manage the credential with `omniroute contexts`",
        )

    def list_names(self) -> list[str]:
        """The single credential this store exposes."""
        return [self._account]


__all__ = [
    "CredentialStore",
    "InMemoryCredentialStore",
    "KeyringCredentialStore",
    "OMNIROUTE_SERVICE",
    "OmniRouteCredentialStore",
    "SERVICE_NAME",
    "default_store",
]
