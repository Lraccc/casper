"""The error taxonomy.

ARCHITECTURE.md §7: errors surface with a cause and a next step. Every
deliberate error derives from `CasperError`, and provider failures translate
into a common taxonomy so the router can reason about fallback without
matching provider-specific text.
"""

from __future__ import annotations

import pytest

from casper.core.errors import (
    AuthError,
    CasperError,
    ConfigError,
    CredentialError,
    LifecycleError,
    PermissionDeniedError,
    ProviderError,
    ProviderTimeoutError,
    RateLimitedError,
    RefusedError,
    StorageError,
    ToolError,
    UnavailableError,
)


class TestHierarchy:
    @pytest.mark.parametrize(
        "error",
        [
            ConfigError,
            CredentialError,
            LifecycleError,
            ProviderError,
            ToolError,
            StorageError,
        ],
    )
    def test_every_error_derives_from_casper_error(self, error):
        assert issubclass(error, CasperError)

    @pytest.mark.parametrize(
        "error",
        [AuthError, ProviderTimeoutError, RateLimitedError, RefusedError, UnavailableError],
    )
    def test_provider_errors_derive_from_provider_error(self, error):
        assert issubclass(error, ProviderError)

    def test_permission_denied_derives_from_tool_error(self):
        assert issubclass(PermissionDeniedError, ToolError)

    def test_casper_error_is_catchable_as_one_family(self):
        with pytest.raises(CasperError):
            raise ConfigError("bad value")

    def test_provider_error_is_catchable_as_provider_error(self):
        with pytest.raises(ProviderError):
            raise RateLimitedError("slow down")


class TestMessages:
    def test_hint_is_appended_to_the_message(self):
        error = ConfigError("bad value", hint="check the config file")
        assert "bad value" in str(error)
        assert "check the config file" in str(error)

    def test_message_without_hint_is_unchanged(self):
        assert str(ConfigError("bad value")) == "bad value"

    def test_hint_is_available_as_an_attribute(self):
        error = ConfigError("bad value", hint="fix it")
        assert error.hint == "fix it"

    def test_refusal_carries_no_retry_hint(self):
        # A refusal is an answer, not a failure to retry.
        assert RefusedError("declined").hint is None
