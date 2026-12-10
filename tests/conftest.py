"""Shared test fixtures."""

from __future__ import annotations

import pytest

from casper.core.logging import clear_secrets


@pytest.fixture(autouse=True)
def _no_leaked_secrets():
    """Registered secrets must not leak between tests."""
    clear_secrets()
    yield
    clear_secrets()
