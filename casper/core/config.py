"""Two-tier configuration.

Per ARCHITECTURE.md §8:

* **System config** — a TOML file, read at startup, changeable only by editing
  the file and restarting.
* **User settings** — a JSON file, editable by the owner (and later by the
  Phase 7 UI), reloaded without a restart.

Credentials live in neither. They live in the OS credential store and are
referenced from config by name only.

Values are validated strictly: an invalid value fails loudly and names the
offending key. Nothing silently falls back to a default.
"""

from __future__ import annotations

import json
import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, TypeVar

from .errors import ConfigError

T = TypeVar("T")

APP_NAME = "CASPER"

LOG_LEVELS = ("debug", "info", "warning", "error")


def default_data_dir() -> Path:
    """The per-user directory CASPER keeps its data in."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / APP_NAME


# --------------------------------------------------------------------------
# validators
# --------------------------------------------------------------------------

Validator = Callable[[Any], Any]


def _as_bool(value: Any, key: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{key} must be a boolean, got {type(value).__name__}")
    return value


def _as_int(value: Any, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{key} must be an integer, got {type(value).__name__}")
    return value


def _as_float(value: Any, key: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{key} must be a number, got {type(value).__name__}")
    return float(value)


def _as_str(value: Any, key: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{key} must be a string, got {type(value).__name__}")
    return value


def _as_optional_str(value: Any, key: str) -> str | None:
    if value is None:
        return None
    return _as_str(value, key)


def _as_log_level(value: Any, key: str) -> str:
    level = _as_str(value, key).lower()
    if level not in LOG_LEVELS:
        raise ConfigError(f"{key} must be one of {', '.join(LOG_LEVELS)}, got {value!r}")
    return level


def _as_ratio(value: Any, key: str) -> float:
    number = _as_float(value, key)
    if not 0.0 <= number <= 1.0:
        raise ConfigError(f"{key} must be between 0.0 and 1.0, got {number}")
    return number


def _as_speed(value: Any, key: str) -> float:
    number = _as_float(value, key)
    if not 0.5 <= number <= 2.0:
        raise ConfigError(f"{key} must be between 0.5 and 2.0, got {number}")
    return number


def _as_positive(value: Any, key: str) -> float:
    number = _as_float(value, key)
    if number <= 0:
        raise ConfigError(f"{key} must be greater than zero, got {number}")
    return number


def _as_optional_int(value: Any, key: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{key} must be an integer, got {type(value).__name__}")
    return value


def _as_model_table(value: Any, key: str) -> dict[str, str]:
    """A table of model assignments, e.g. `[models] coding = "vendor/code"`.

    The keys are task categories and the values are model identifiers. The
    keys are not checked against a fixed list: a category the router does not
    know about is still a valid assignment.
    """
    if not isinstance(value, dict):
        raise ConfigError(f"{key} must be a table, got {type(value).__name__}")
    assignments: dict[str, str] = {}
    for name, model in value.items():
        if not isinstance(name, str) or not isinstance(model, str):
            raise ConfigError(f"{key}.{name} must be a model identifier string")
        if not model.strip():
            raise ConfigError(f"{key}.{name} must not be empty")
        assignments[name] = model
    return assignments


# --------------------------------------------------------------------------
# system config
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SystemConfig:
    """System-level settings. Restart required to change."""

    log_level: str = "info"
    log_to_file: bool = True
    log_file_max_bytes: int = 5 * 1024 * 1024
    log_backup_count: int = 3
    provider_timeout_seconds: float = 120.0
    provider_max_retries: int = 2
    data_dir: str = field(default_factory=lambda: str(default_data_dir()))
    provider_base_url: str = "http://127.0.0.1:20128/v1"
    provider_model: str = ""
    provider_credential_name: str = "omniroute"
    #: Task-specific model assignments, e.g. `{"coding": "vendor/code-model"}`.
    models: dict[str, str] = field(default_factory=dict)
    #: The context window of the configured model, when the owner knows it.
    #: `None` means "not known", and no limit is enforced.
    model_context_size: int | None = None
    #: Which search backend the `web_search` tool uses. Empty means no
    #: backend is configured and the tool refuses to run.
    search_provider: str = ""
    #: The name of the search credential in the OS credential store. The key
    #: itself is never in this file.
    search_credential_name: str = "tavily"
    #: The search backend's endpoint. It may only ever name Tavily's own
    #: `/search` endpoint: the provider refuses anything else, so a stray
    #: setting cannot send the API key to another host. The model never
    #: supplies it.
    search_base_url: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SystemConfig:
        validators = _SYSTEM_VALIDATORS
        unknown = set(raw) - set(validators)
        if unknown:
            raise ConfigError(f"unknown config key(s): {', '.join(sorted(unknown))}")
        values: dict[str, Any] = {}
        for key, value in raw.items():
            try:
                values[key] = validators[key](value, key)
            except ConfigError as exc:
                raise ConfigError(str(exc)) from exc
        return cls(**values)

    @classmethod
    def load(cls, path: Path | None = None) -> SystemConfig:
        """Load system config from TOML. A missing file yields the defaults."""
        if path is None:
            path = default_data_dir() / "config.toml"
        if not path.exists():
            return cls()
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise ConfigError(f"could not read {path}: {exc}") from exc
        try:
            raw = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{path} is not valid TOML: {exc}") from exc
        except OSError as exc:
            raise ConfigError(f"could not read {path}: {exc}") from exc
        return cls.from_dict(raw)


_SYSTEM_VALIDATORS: dict[str, Validator] = {
    "log_level": _as_log_level,
    "log_to_file": _as_bool,
    "log_file_max_bytes": _as_int,
    "log_backup_count": _as_int,
    "provider_timeout_seconds": _as_positive,
    "provider_max_retries": _as_int,
    "data_dir": _as_str,
    "provider_base_url": _as_str,
    "provider_model": _as_str,
    "provider_credential_name": _as_str,
    "models": _as_model_table,
    "model_context_size": _as_optional_int,
    "search_provider": _as_str,
    "search_credential_name": _as_str,
    "search_base_url": _as_str,
}


# --------------------------------------------------------------------------
# user settings
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UserSettings:
    """Owner-facing settings.

    The settings can be changed and saved while CASPER is running, and
    the ones that only tune behaviour take effect at once. The ones that
    decide *whether* a subsystem exists — the voice subsystem, the memory
    service, the conversation store — are read when CASPER starts, so a
    change to them takes hold at the next start.
    """

    #: The Kokoro voice pack to speak with. The names are Kokoro's own
    #: (`am_michael`, `bm_george`, ...), and the default is one of them:
    #: a name that is not in the pack makes synthesis fail.
    voice: str = "am_michael"
    voice_speed: float = 1.0
    wake_sensitivity: float = 0.7
    default_model: str | None = None
    memory_enabled: bool = True
    conversation_logging: bool = True
    #: Whether the voice subsystem runs at all. Off by default: voice is an
    #: optional interface, and CASPER must work exactly as it did before it.
    voice_enabled: bool = False
    #: Whether a key must be held down to talk, rather than a wake word.
    push_to_talk: bool = True
    #: Whether speaking interrupts CASPER's own speech.
    barge_in_enabled: bool = False

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> UserSettings:
        validators = _SETTINGS_VALIDATORS
        unknown = set(raw) - set(validators)
        if unknown:
            raise ConfigError(f"unknown setting(s): {', '.join(sorted(unknown))}")
        values: dict[str, Any] = {}
        for key, value in raw.items():
            values[key] = validators[key](value, key)
        return cls(**values)

    @classmethod
    def load(cls, path: Path | None = None) -> UserSettings:
        """Load user settings from JSON. A missing file yields the defaults."""
        if path is None:
            path = default_data_dir() / "settings.json"
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"{path} is not valid JSON: {exc}") from exc
        except OSError as exc:
            raise ConfigError(f"could not read {path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"{path} must contain a JSON object")
        return cls.from_dict(raw)

    def replace(self, changes: dict[str, Any]) -> UserSettings:
        """A copy with some fields changed.

        The unknown-key check and the validation live in one place — the
        same validators `from_dict` uses — so a partial update from the
        HUD is held to exactly the same rules as a whole file read.
        """
        unknown = set(changes) - set(_SETTINGS_VALIDATORS)
        if unknown:
            raise ConfigError(f"unknown setting(s): {', '.join(sorted(unknown))}")
        values = {key: getattr(self, key) for key in _SETTINGS_VALIDATORS}
        for key, value in changes.items():
            values[key] = _SETTINGS_VALIDATORS[key](value, key)
        return UserSettings(**values)

    def to_dict(self) -> dict[str, Any]:
        """The settings as plain data."""
        return {key: getattr(self, key) for key in _SETTINGS_VALIDATORS}

    def save(self, path: Path | None = None) -> Path:
        """Write the settings back to disk.

        The payload is built from the dataclass's own fields rather than
        written out by hand. A hand-written list silently drops any field
        added later — and `from_dict()` rejects unknown keys, so a setting
        that was never written could never be read back either.
        """
        if path is None:
            path = default_data_dir() / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {key: getattr(self, key) for key in _SETTINGS_VALIDATORS}
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return path


_SETTINGS_VALIDATORS: dict[str, Validator] = {
    "voice": _as_str,
    "voice_speed": _as_speed,
    "wake_sensitivity": _as_ratio,
    "default_model": _as_optional_str,
    "memory_enabled": _as_bool,
    "conversation_logging": _as_bool,
    "voice_enabled": _as_bool,
    "push_to_talk": _as_bool,
    "barge_in_enabled": _as_bool,
}


__all__ = [
    "APP_NAME",
    "SystemConfig",
    "UserSettings",
    "default_data_dir",
]
