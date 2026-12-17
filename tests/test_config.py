"""Configuration loading and validation.

ARCHITECTURE.md §8: an invalid value fails loudly and names the offending key.
Nothing silently falls back to a default.
"""

from __future__ import annotations

import json

import pytest

from casper.core.config import SystemConfig, UserSettings
from casper.core.errors import ConfigError


class TestSystemConfig:
    def test_missing_file_yields_defaults(self, tmp_path):
        config = SystemConfig.load(tmp_path / "absent.toml")
        assert config.log_level == "info"
        assert config.provider_max_retries == 2

    def test_reads_toml(self, tmp_path):
        path = tmp_path / "config.toml"
        path.write_text('log_level = "debug"\nprovider_max_retries = 5\n', encoding="utf-8")
        config = SystemConfig.load(path)
        assert config.log_level == "debug"
        assert config.provider_max_retries == 5

    def test_invalid_toml_raises(self, tmp_path):
        path = tmp_path / "config.toml"
        path.write_text("this is not = = toml", encoding="utf-8")
        with pytest.raises(ConfigError, match="not valid TOML"):
            SystemConfig.load(path)

    def test_unknown_key_is_rejected(self):
        with pytest.raises(ConfigError, match="unknown config key"):
            SystemConfig.from_dict({"nope": 1})

    def test_bad_type_names_the_key(self):
        with pytest.raises(ConfigError, match="log_level must be a string"):
            SystemConfig.from_dict({"log_level": 3})

    def test_bad_log_level_lists_valid_options(self):
        with pytest.raises(ConfigError, match="debug, info, warning, error"):
            SystemConfig.from_dict({"log_level": "verbose"})

    def test_non_positive_timeout_rejected(self):
        with pytest.raises(ConfigError, match="provider_timeout_seconds"):
            SystemConfig.from_dict({"provider_timeout_seconds": 0})

    def test_a_byte_order_mark_is_tolerated(self, tmp_path):
        """Windows editors write a BOM; it must not break the config."""
        path = tmp_path / "config.toml"
        path.write_bytes('log_level = "debug"\n'.encode("utf-8-sig"))
        config = SystemConfig.load(path)
        assert config.log_level == "debug"


class TestModelConfiguration:
    """The `[models]` table: task-specific model assignments."""

    def test_a_model_table_is_read(self):
        config = SystemConfig.from_dict({"models": {"coding": "vendor/coder"}})
        assert config.models == {"coding": "vendor/coder"}

    def test_an_empty_model_table_is_allowed(self):
        config = SystemConfig.from_dict({"models": {}})
        assert config.models == {}

    def test_a_model_table_must_be_a_table(self):
        with pytest.raises(ConfigError, match="models must be a table"):
            SystemConfig.from_dict({"models": "vendor/coder"})

    def test_an_empty_assignment_is_refused(self):
        with pytest.raises(ConfigError, match="must not be empty"):
            SystemConfig.from_dict({"models": {"coding": "  "}})

    def test_a_non_string_assignment_is_refused(self):
        with pytest.raises(ConfigError, match="must be a model identifier string"):
            SystemConfig.from_dict({"models": {"coding": 3}})

    def test_an_unknown_category_is_allowed(self):
        """Categories are extensible; the config does not close the set."""
        config = SystemConfig.from_dict({"models": {"cooking": "vendor/chef"}})
        assert config.models["cooking"] == "vendor/chef"

    def test_the_context_size_is_read(self):
        config = SystemConfig.from_dict({"model_context_size": 32000})
        assert config.model_context_size == 32000

    def test_an_unknown_context_size_is_allowed(self):
        config = SystemConfig.from_dict({"model_context_size": None})
        assert config.model_context_size is None

    def test_a_bad_context_size_names_the_key(self):
        with pytest.raises(ConfigError, match="model_context_size must be an integer"):
            SystemConfig.from_dict({"model_context_size": "big"})


class TestUserSettings:
    def test_missing_file_yields_defaults(self, tmp_path):
        settings = UserSettings.load(tmp_path / "absent.json")
        # The default has to be a real Kokoro voice name: a name that is not
        # in the pack makes synthesis fail.
        assert settings.voice == "am_michael"
        assert settings.wake_sensitivity == 0.7

    def test_reads_json(self, tmp_path):
        path = tmp_path / "settings.json"
        path.write_text(json.dumps({"voice": "calm_baritone"}), encoding="utf-8")
        assert UserSettings.load(path).voice == "calm_baritone"

    def test_invalid_json_raises(self, tmp_path):
        path = tmp_path / "settings.json"
        path.write_text("{not json", encoding="utf-8")
        with pytest.raises(ConfigError, match="not valid JSON"):
            UserSettings.load(path)

    def test_non_object_json_rejected(self, tmp_path):
        path = tmp_path / "settings.json"
        path.write_text("[1, 2, 3]", encoding="utf-8")
        with pytest.raises(ConfigError, match="must contain a JSON object"):
            UserSettings.load(path)

    def test_unknown_setting_is_rejected(self):
        with pytest.raises(ConfigError, match="unknown setting"):
            UserSettings.from_dict({"colour": "blue"})

    def test_wake_sensitivity_must_be_a_ratio(self):
        with pytest.raises(ConfigError, match="between 0.0 and 1.0"):
            UserSettings.from_dict({"wake_sensitivity": 1.5})

    def test_voice_speed_bounded(self):
        with pytest.raises(ConfigError, match="between 0.5 and 2.0"):
            UserSettings.from_dict({"voice_speed": 5.0})

    def test_save_round_trips(self, tmp_path):
        path = tmp_path / "nested" / "settings.json"
        settings = UserSettings.from_dict({"voice": "deep_bass", "voice_speed": 0.9})
        settings.save(path)
        loaded = UserSettings.load(path)
        assert loaded.voice == "deep_bass"
        assert loaded.voice_speed == 0.9

    def test_saved_file_is_readable_json(self, tmp_path):
        path = tmp_path / "settings.json"
        UserSettings().save(path)
        assert isinstance(json.loads(path.read_text(encoding="utf-8")), dict)
