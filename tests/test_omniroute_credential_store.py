"""OmniRoute credential store tests.

The store reads the exact entry OmniRoute's CLI keeps in Windows Credential
Manager, decodes its UTF-8 blob, and extracts the API key. These tests mock
the credential manager; they never touch the real one.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import pytest

from casper.core.credentials import OmniRouteCredentialStore
from casper.core.errors import AuthError, CredentialError
from casper.core.logging import clear_secrets

# The target keytar actually wrote, and the account it wrote it under.
EXPECTED_TARGET = "omniroute-cli/omniroute-cli:context:worker"
EXPECTED_ACCOUNT = "omniroute-cli:context:worker"


def make_blob(payload: dict[str, Any]) -> bytes:
    """A credential blob in the UTF-8 form keytar writes."""
    return json.dumps(payload).encode("utf-8")


@pytest.fixture
def credential_manager():
    """Patch the credential manager the store reaches through.

    Yields the mock `win32cred` module. `mock_cred_read` sets what the
    lookup returns; `mock_cred_read.side_effect` sets what it raises.
    """
    with patch("win32ctypes.pywin32.win32cred.CredRead") as mock_cred_read:
        with patch("win32ctypes.pywin32.win32cred.CRED_TYPE_GENERIC", 1):
            with patch("win32ctypes.pywin32.pywintypes.error") as mock_error:
                yield mock_cred_read, mock_error


class NotFoundError(Exception):
    """Simulates ERROR_NOT_FOUND from the credential manager."""
    winerror = 1168
    funcname = "CredRead"
    strerror = "The specified credential was not found."


def not_found():
    """Factory for ERROR_NOT_FOUND errors."""
    return NotFoundError()


class TestOmniRouteCredentialStore:
    @pytest.fixture(autouse=True)
    def _clear_secrets(self):
        clear_secrets()
        yield
        clear_secrets()

    def test_successful_retrieval(self, credential_manager):
        """A well-formed credential returns its API key."""
        mock_cred_read, _ = credential_manager
        mock_cred_read.return_value = {
            "CredentialBlob": make_blob({"apiKey": "sk-omniroute-1234567890abcdef"})
        }

        store = OmniRouteCredentialStore(context="worker")
        assert store.get("omniroute") == "sk-omniroute-1234567890abcdef"

    def test_reads_the_exact_target_keytar_wrote(self, credential_manager):
        """The lookup uses the target name keytar wrote, not the service alone."""
        mock_cred_read, _ = credential_manager
        mock_cred_read.return_value = {"CredentialBlob": make_blob({"apiKey": "sk-x"})}

        OmniRouteCredentialStore(context="worker").get("omniroute")

        assert mock_cred_read.call_args.kwargs["TargetName"] == EXPECTED_TARGET

    def test_utf8_decoding(self, credential_manager):
        """The blob is decoded as UTF-8; UTF-16 would corrupt it."""
        mock_cred_read, _ = credential_manager
        api_key = "sk-utf8-éèê"
        mock_cred_read.return_value = {"CredentialBlob": make_blob({"apiKey": api_key})}

        assert OmniRouteCredentialStore().get("omniroute") == api_key

    def test_invalid_utf8_raises_credential_error(self, credential_manager):
        """A blob that is not valid UTF-8 raises CredentialError."""
        mock_cred_read, _ = credential_manager
        mock_cred_read.return_value = {"CredentialBlob": b"\xff\xfe\xfd"}

        with pytest.raises(CredentialError, match="not valid UTF-8"):
            OmniRouteCredentialStore().get("omniroute")

    def test_invalid_json_raises_credential_error(self, credential_manager):
        """A blob that is not valid JSON raises CredentialError."""
        mock_cred_read, _ = credential_manager
        mock_cred_read.return_value = {"CredentialBlob": b"not json at all"}

        with pytest.raises(CredentialError, match="not valid JSON"):
            OmniRouteCredentialStore().get("omniroute")

    def test_non_object_json_raises_credential_error(self, credential_manager):
        """A blob that decodes to a JSON array raises CredentialError."""
        mock_cred_read, _ = credential_manager
        mock_cred_read.return_value = {"CredentialBlob": b'["not", "an", "object"]'}

        with pytest.raises(CredentialError, match="not a JSON object"):
            OmniRouteCredentialStore().get("omniroute")

    def test_missing_api_key_raises_credential_error(self, credential_manager):
        """A blob without an apiKey field raises CredentialError."""
        mock_cred_read, _ = credential_manager
        mock_cred_read.return_value = {
            "CredentialBlob": make_blob({"accessToken": "some-token"})
        }

        with pytest.raises(CredentialError, match="holds no API key"):
            OmniRouteCredentialStore().get("omniroute")

    def test_empty_api_key_raises_credential_error(self, credential_manager):
        """An empty apiKey string raises CredentialError."""
        mock_cred_read, _ = credential_manager
        mock_cred_read.return_value = {"CredentialBlob": make_blob({"apiKey": ""})}

        with pytest.raises(CredentialError, match="holds no API key"):
            OmniRouteCredentialStore().get("omniroute")

    def test_missing_credential_returns_none(self, credential_manager):
        """When the entry does not exist, get() returns None."""
        mock_cred_read, _ = credential_manager
        mock_cred_read.side_effect = not_found()

        assert OmniRouteCredentialStore().get("omniroute") is None

    def test_other_credread_error_raises_credential_error(self, credential_manager):
        """A failure other than ERROR_NOT_FOUND raises CredentialError."""
        mock_cred_read, _ = credential_manager

        class _Error(Exception):
            winerror = 5
            funcname = "CredRead"
            strerror = "Access is denied."

        mock_cred_read.side_effect = _Error

        with pytest.raises(CredentialError, match="could not read the OmniRoute credential"):
            OmniRouteCredentialStore().get("omniroute")

    def test_set_is_rejected(self):
        """The store is read-only: it never rewrites OmniRoute's entry."""
        with pytest.raises(CredentialError, match="read-only"):
            OmniRouteCredentialStore().set("any", "secret")

    def test_delete_is_rejected(self):
        """The store is read-only: it never deletes OmniRoute's entry."""
        with pytest.raises(CredentialError, match="read-only"):
            OmniRouteCredentialStore().delete("any")

    def test_list_names_returns_the_account(self):
        """list_names() names the single credential this store exposes."""
        assert OmniRouteCredentialStore().list_names() == [EXPECTED_ACCOUNT]

    def test_a_different_context_gets_a_different_target(self, credential_manager):
        """Each OmniRoute context is its own credential entry."""
        mock_cred_read, _ = credential_manager
        mock_cred_read.return_value = {"CredentialBlob": make_blob({"apiKey": "sk-x"})}

        OmniRouteCredentialStore(context="other").get("omniroute")

        target = mock_cred_read.call_args.kwargs["TargetName"]
        assert target == "omniroute-cli/omniroute-cli:context:other"

    def test_secret_is_masked_in_the_logs(self, credential_manager):
        """The returned key is registered with the logging redaction system."""
        from casper.core.logging import redact

        mock_cred_read, _ = credential_manager
        key = "sk-secret-that-must-be-masked"
        mock_cred_read.return_value = {"CredentialBlob": make_blob({"apiKey": key})}

        returned = OmniRouteCredentialStore().get("omniroute")

        masked = redact({"message": f"sent {returned} upstream"})["message"]
        assert masked == "sent ***REDACTED*** upstream"
        assert key not in masked

    def test_error_messages_never_contain_the_secret(self, credential_manager):
        """A malformed credential is reported without leaking its content."""
        mock_cred_read, _ = credential_manager
        mock_cred_read.return_value = {"CredentialBlob": b"sk-should-not-appear"}

        with pytest.raises(CredentialError) as exc:
            OmniRouteCredentialStore().get("omniroute")

        assert "sk-should-not-appear" not in str(exc.value)


class TestStoreSelection:
    """The CLI picks the OmniRoute store only for the OmniRoute credential."""

    def test_omniroute_credential_uses_the_omniroute_store(self):
        from casper.cli import _build_provider
        from casper.core.config import SystemConfig
        from casper.core.credentials import OmniRouteCredentialStore

        config = SystemConfig(
            provider_model="openrouter/some-model:free",
            provider_credential_name="omniroute",
        )
        provider = _build_provider(config)

        assert isinstance(provider._credentials, OmniRouteCredentialStore)

    def test_another_credential_uses_the_default_store(self):
        from casper.cli import _build_provider
        from casper.core.config import SystemConfig
        from casper.core.credentials import KeyringCredentialStore

        config = SystemConfig(
            provider_model="some-model",
            provider_credential_name="something-else",
        )
        provider = _build_provider(config)

        assert isinstance(provider._credentials, KeyringCredentialStore)


class TestProviderIntegration:
    """The provider adapter reaches the key through this store."""

    async def test_the_adapter_reads_the_key_from_the_store(self, credential_manager):
        """The key the adapter sends upstream is the one OmniRoute stored."""
        mock_cred_read, _ = credential_manager
        mock_cred_read.return_value = {
            "CredentialBlob": make_blob({"apiKey": "sk-from-omniroute"})
        }

        provider = _make_provider()
        assert provider._api_key() == "sk-from-omniroute"

    async def test_a_rejected_credential_raises_an_auth_error(self, credential_manager):
        """A gateway that refuses the key surfaces as an AuthError."""
        import httpx2
        import openai

        mock_cred_read, _ = credential_manager
        mock_cred_read.return_value = {
            "CredentialBlob": make_blob({"apiKey": "sk-rejected-key"})
        }

        provider = _make_provider()
        request = httpx2.Request("GET", "http://x/v1/models")
        response = httpx2.Response(401, request=request)

        class FailingModels:
            async def list(self):
                raise openai.AuthenticationError(
                    "invalid api key", response=response, body=None
                )

        provider._client = type("Client", (), {})()
        provider._client.models = type("Models", (), {"list": FailingModels().list})()

        with pytest.raises(AuthError) as exc:
            await provider.models()

        assert "sk-rejected-key" not in str(exc.value)


def _make_provider():
    """A provider wired to the OmniRoute store, with no retries."""
    from casper.providers.openai_compat import OpenAICompatibleProvider, ProviderSettings

    settings = ProviderSettings(
        base_url="http://127.0.0.1:20128/v1",
        model="probe/model:free",
        credential_name="omniroute",
        timeout_seconds=1.0,
        max_retries=0,
    )
    return OpenAICompatibleProvider(settings, OmniRouteCredentialStore())
