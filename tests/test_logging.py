"""Secret redaction and structured logging.

ARCHITECTURE.md §3.18: credentials and sensitive values never reach the log.
Redaction happens at the logging boundary, so a secret registered once is
masked everywhere.
"""

from __future__ import annotations

import io
import json
import logging

import pytest

from casper.core.logging import (
    MASK,
    clear_secrets,
    close_handlers,
    configure_logging,
    correlated,
    redact,
    register_secret,
)


class TestRedaction:
    def test_registered_secret_is_masked_in_strings(self):
        register_secret("sk-ant-super-secret-value")
        assert MASK in redact("the key is sk-ant-super-secret-value here")

    def test_registered_secret_is_masked_in_dicts(self):
        register_secret("hunter2hunter2")
        result = redact({"nested": {"key": "hunter2hunter2"}})
        assert MASK in result["nested"]["key"]

    def test_sensitive_keys_masked_by_name(self):
        result = redact({"api_key": "anything", "Authorization": "Bearer x"})
        assert result["api_key"] == MASK
        assert result["Authorization"] == MASK

    def test_sensitive_keys_masked_regardless_of_case(self):
        assert redact({"API_KEY": "x"})["API_KEY"] == MASK
        assert redact({"Password": "x"})["Password"] == MASK

    def test_secret_masked_inside_lists(self):
        register_secret("s3cr3t-value-here")
        result = redact(["prefix s3cr3t-value-here suffix"])
        assert MASK in result[0]

    def test_short_values_are_not_registered(self):
        # Masking a 3-character string would mangle unrelated text.
        register_secret("abc")
        assert redact("abc") == "abc"

    def test_non_string_values_pass_through(self):
        assert redact(42) == 42
        assert redact(None) is None
        assert redact(True) is True


class TestStructuredLogging:
    @pytest.fixture
    def log_stream(self):
        return io.StringIO()

    def test_emits_json_lines(self, log_stream):
        configure_logging("info", stream=log_stream)
        logging.getLogger("casper.test").info("hello")
        line = log_stream.getvalue().strip()
        payload = json.loads(line)
        assert payload["message"] == "hello"
        assert payload["level"] == "info"

    def test_correlation_id_is_present(self, log_stream):
        configure_logging("info", stream=log_stream)
        with correlated("abc123"):
            logging.getLogger("casper.test").info("traced")
        payload = json.loads(log_stream.getvalue().strip())
        assert payload["correlation_id"] == "abc123"

    def test_correlation_id_resets_after_block(self, log_stream):
        configure_logging("info", stream=log_stream)
        with correlated("abc123"):
            pass
        logging.getLogger("casper.test").info("untraced")
        payload = json.loads(log_stream.getvalue().strip())
        assert payload["correlation_id"] == "-"

    def test_secret_never_reaches_the_log(self, log_stream):
        configure_logging("info", stream=log_stream)
        register_secret("sk-ant-do-not-log-this")
        logging.getLogger("casper.test").info("using sk-ant-do-not-log-this")
        output = log_stream.getvalue()
        assert "sk-ant-do-not-log-this" not in output
        assert MASK in output

    def test_context_is_redacted(self, log_stream):
        configure_logging("info", stream=log_stream)
        logging.getLogger("casper.test").info(
            "call", extra={"context": {"api_key": "leaked-value", "model": "opus"}}
        )
        payload = json.loads(log_stream.getvalue().strip())
        assert payload["context"]["api_key"] == MASK
        assert payload["context"]["model"] == "opus"

    def test_log_file_is_written(self, tmp_path):
        log_file = tmp_path / "logs" / "casper.log"
        configure_logging("info", log_file=log_file, stream=io.StringIO())
        logging.getLogger("casper.test").info("to disk")
        assert "to disk" in log_file.read_text(encoding="utf-8")

    def test_level_filters_lower_messages(self, log_stream):
        configure_logging("warning", stream=log_stream)
        logging.getLogger("casper.test").info("suppressed")
        logging.getLogger("casper.test").warning("kept")
        output = log_stream.getvalue()
        assert "suppressed" not in output
        assert "kept" in output

    def test_the_log_file_is_released_when_the_handlers_close(self, tmp_path):
        """On Windows an open log file stays locked, so it must be closed."""
        log_file = tmp_path / "casper.log"
        configure_logging("info", log_file=log_file, stream=io.StringIO())
        logging.getLogger("casper.test").info("to disk")

        close_handlers(logging.getLogger("casper"))

        # The file can be renamed only when nothing holds it open.
        renamed = tmp_path / "renamed.log"
        log_file.rename(renamed)
        assert renamed.exists()

    def test_reconfiguring_closes_the_previous_handlers(self, tmp_path):
        first = tmp_path / "first.log"
        configure_logging("info", log_file=first, stream=io.StringIO())
        configure_logging("info", log_file=tmp_path / "second.log", stream=io.StringIO())

        renamed = tmp_path / "first-renamed.log"
        first.rename(renamed)
        assert renamed.exists()
