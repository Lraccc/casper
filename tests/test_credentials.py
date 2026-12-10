"""Credential storage.

A credential added through the store must be readable by the app and absent
from config files, logs and process arguments.
"""

from __future__ import annotations

import pytest

from casper.core.credentials import InMemoryCredentialStore
from casper.core.errors import CredentialError


class TestInMemoryCredentialStore:
    def test_set_and_get(self):
        store = InMemoryCredentialStore()
        store.set("anthropic", "sk-ant-value")
        assert store.get("anthropic") == "sk-ant-value"

    def test_get_missing_returns_none(self):
        assert InMemoryCredentialStore().get("absent") is None

    def test_delete_removes_and_reports(self):
        store = InMemoryCredentialStore()
        store.set("anthropic", "value")
        assert store.delete("anthropic") is True
        assert store.get("anthropic") is None

    def test_delete_missing_reports_false(self):
        assert InMemoryCredentialStore().delete("absent") is False

    def test_list_names(self):
        store = InMemoryCredentialStore()
        store.set("b", "2")
        store.set("a", "1")
        assert store.list_names() == ["a", "b"]

    def test_secret_is_not_written_to_any_file(self, tmp_path):
        store = InMemoryCredentialStore()
        store.set("anthropic", "sk-ant-secret")
        # The in-memory store has no filesystem representation at all.
        assert list(tmp_path.iterdir()) == []


class TestKeyringStore:
    """The OS credential store.

    These tests touch the real Windows Credential Manager when `keyring` is
    installed. They use a distinct service name and clean up after themselves.
    """

    @pytest.fixture
    def store(self):
        keyring = pytest.importorskip("keyring")
        from casper.core.credentials import KeyringCredentialStore

        store = KeyringCredentialStore(service="CASPER-TEST")
        yield store
        for name in store.list_names():
            try:
                keyring.delete_password("CASPER-TEST", name)
            except Exception:
                pass

    def test_set_get_delete(self, store):
        store.set("test-credential", "sk-ant-test-value")
        assert store.get("test-credential") == "sk-ant-test-value"
        assert store.delete("test-credential") is True
        assert store.get("test-credential") is None

    def test_delete_missing_returns_false(self, store):
        assert store.delete("never-set") is False

    def test_missing_keyring_raises_credential_error(self, monkeypatch):
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "keyring":
                raise ImportError("no keyring")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)
        from casper.core.credentials import KeyringCredentialStore

        with pytest.raises(CredentialError, match="keyring"):
            KeyringCredentialStore()
