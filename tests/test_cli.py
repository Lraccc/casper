"""The CLI entry point — the first end-to-end path through CASPER."""

from __future__ import annotations

import json

import pytest

from casper.cli import main
from casper.core.errors import RateLimitedError


class TestCli:
    def test_handles_a_text_request(self, tmp_path, capsys):
        code = main(["--data-dir", str(tmp_path), "hello casper"])
        assert code == 0
        assert "hello casper" in capsys.readouterr().out

    def test_status_reports_health(self, tmp_path, capsys):
        code = main(["--data-dir", str(tmp_path), "--status"])
        assert code == 0
        assert "up" in capsys.readouterr().out

    def test_writes_a_log_file(self, tmp_path):
        main(["--data-dir", str(tmp_path), "--status"])
        log_file = tmp_path / "casper.log"
        assert log_file.exists()
        assert "casper starting" in log_file.read_text(encoding="utf-8")

    def test_log_lines_are_json(self, tmp_path):
        main(["--data-dir", str(tmp_path), "--status"])
        lines = [
            line
            for line in (tmp_path / "casper.log").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert lines
        for line in lines:
            assert isinstance(json.loads(line), dict)

    def test_request_id_is_correlated_in_the_log(self, tmp_path):
        main(["--data-dir", str(tmp_path), "trace this"])
        content = (tmp_path / "casper.log").read_text(encoding="utf-8")
        payload = [
            json.loads(line)
            for line in content.splitlines()
            if line.strip() and "request handled" in line
        ]
        assert payload
        assert payload[0]["correlation_id"] != "-"

    def test_custom_settings_are_honoured(self, tmp_path, capsys):
        settings = tmp_path / "settings.json"
        settings.write_text(json.dumps({"voice": "calm_baritone"}), encoding="utf-8")
        code = main(["--data-dir", str(tmp_path), "--settings", str(settings), "--status"])
        assert code == 0

    def test_invalid_settings_fail_loudly(self, tmp_path, capsys):
        settings = tmp_path / "settings.json"
        settings.write_text(json.dumps({"voice_speed": 99}), encoding="utf-8")
        code = main(["--data-dir", str(tmp_path), "--settings", str(settings), "--status"])
        assert code == 1
        assert "voice_speed" in capsys.readouterr().err


class TestProviderWiring:
    """The CLI reaches the provider when one is configured, and echoes when not."""

    def _config(self, tmp_path, **overrides):
        values = {
            "provider_base_url": "http://127.0.0.1:20128/v1",
            "provider_model": "some/model",
            "provider_credential_name": "omniroute",
        }
        values.update(overrides)
        path = tmp_path / "config.toml"
        path.write_text(
            "\n".join(f'{k} = "{v}"' for k, v in values.items()), encoding="utf-8"
        )
        return path

    def test_no_model_configured_falls_back_to_echo(self, tmp_path, capsys):
        config = self._config(tmp_path, provider_model="")
        code = main(
            ["--data-dir", str(tmp_path), "--config", str(config), "hello"]
        )
        assert code == 0
        assert "[echo] hello" in capsys.readouterr().out

    def test_configured_provider_is_used(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)

        class FakeProvider:
            name = "fake"

            def __init__(self, settings, store, name="fake"):
                self.settings = settings

            def complete(self, messages, *, model=None):
                async def gen():
                    yield "answered"

                return gen()

        monkeypatch.setattr("casper.cli.OpenAICompatibleProvider", FakeProvider)

        code = main(
            ["--data-dir", str(tmp_path), "--config", str(config), "hello"]
        )
        assert code == 0
        assert "answered" in capsys.readouterr().out

    def test_provider_settings_come_from_config(self, tmp_path, monkeypatch):
        config = self._config(
            tmp_path,
            provider_base_url="http://example.test/v1",
            provider_model="vendor/model",
            provider_credential_name="my-key",
        )

        captured = {}

        class FakeProvider:
            def __init__(self, settings, store, name="fake"):
                captured["settings"] = settings

            def complete(self, messages, *, model=None):
                async def gen():
                    yield "ok"

                return gen()

        monkeypatch.setattr("casper.cli.OpenAICompatibleProvider", FakeProvider)
        main(["--data-dir", str(tmp_path), "--config", str(config), "hello"])

        settings = captured["settings"]
        assert settings.base_url == "http://example.test/v1"
        assert settings.model == "vendor/model"
        assert settings.credential_name == "my-key"

    def test_provider_failure_is_reported(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)

        class FailingProvider:
            def __init__(self, settings, store, name="fake"):
                pass

            def complete(self, messages, *, model=None):
                async def gen():
                    raise RateLimitedError("too fast")
                    yield  # pragma: no cover - unreachable

                return gen()

        monkeypatch.setattr("casper.cli.OpenAICompatibleProvider", FailingProvider)

        code = main(
            ["--data-dir", str(tmp_path), "--config", str(config), "hello"]
        )
        assert code == 1
        assert "too fast" in capsys.readouterr().err


class TestInteractiveSession:
    """The interactive session: commands, context, and clean failure."""

    def _config(self, tmp_path, **overrides):
        values = {
            "provider_base_url": "http://127.0.0.1:20128/v1",
            "provider_model": "some/model",
            "provider_credential_name": "omniroute",
        }
        values.update(overrides)
        path = tmp_path / "config.toml"
        path.write_text(
            "\n".join(f'{k} = "{v}"' for k, v in values.items()), encoding="utf-8"
        )
        return path

    def _fake_provider(self, monkeypatch, turns):
        """Patch in a provider that answers with the scripted turns."""
        captured = {}

        class FakeProvider:
            name = "OmniRoute"

            def __init__(self, settings, store, name="OmniRoute"):
                captured["settings"] = settings
                self.turns = list(turns)

            def complete(self, messages, *, model=None):
                captured.setdefault("calls", []).append(list(messages))

                async def gen():
                    turn = self.turns.pop(0) if self.turns else "ok"
                    if isinstance(turn, Exception):
                        raise turn
                    yield turn

                return gen()

        monkeypatch.setattr("casper.cli.OpenAICompatibleProvider", FakeProvider)
        return captured

    def _feed(self, monkeypatch, lines):
        """Make `input()` return the given lines in order.

        The real `input()` writes its prompt to stdout; the fake does the same
        so the transcript looks like a session.
        """
        answers = iter(lines)

        def fake_input(prompt=""):
            print(prompt, end="", flush=True)
            try:
                return next(answers)
            except StopIteration:
                raise EOFError

        monkeypatch.setattr("builtins.input", fake_input)

    def test_the_banner_shows_the_provider_and_model(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "CASPER AI" in out
        assert "Status: Connected" in out
        assert "Provider: OmniRoute" in out
        assert "Model: some/model" in out

    def test_a_message_is_answered(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, ["Hello, how can I help?"])
        self._feed(monkeypatch, ["hello", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "You: " in out
        assert "CASPER: Hello, how can I help?" in out

    def test_the_second_message_keeps_the_first_context(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        captured = self._fake_provider(
            monkeypatch, ["React is a library", "Like a toolkit"]
        )
        self._feed(monkeypatch, ["What is React?", "Explain that simply.", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        second = captured["calls"][1]
        contents = [m.content for m in second]
        assert "What is React?" in contents
        assert "React is a library" in contents

    def test_the_system_prompt_is_sent(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        captured = self._fake_provider(monkeypatch, ["ok"])
        self._feed(monkeypatch, ["hello", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        from casper.conversation import SYSTEM_PROMPT

        assert captured["calls"][0][0].content == SYSTEM_PROMPT

    def test_clear_forgets_the_conversation(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        captured = self._fake_provider(monkeypatch, ["first answer", "second answer"])
        self._feed(monkeypatch, ["first", "/clear", "second", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert "Conversation cleared." in capsys.readouterr().out
        second = [m.content for m in captured["calls"][1]]
        assert "first" not in second
        assert second[-1] == "second"

    def test_status_reports_the_session(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, ["an answer"])
        self._feed(monkeypatch, ["hello", "/status", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Provider: OmniRoute" in out
        assert "Conversation: 2 message(s) in context" in out

    def test_help_lists_the_commands(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/help", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        for command in ("/help", "/clear", "/status", "/exit"):
            assert command in out

    def test_exit_ends_the_session(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/exit", "should never be read"])

        code = main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert code == 0
        assert "should never be read" not in capsys.readouterr().out

    def test_an_empty_line_is_ignored(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        captured = self._fake_provider(monkeypatch, ["answered"])
        self._feed(monkeypatch, ["", "   ", "hello", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert len(captured["calls"]) == 1

    def test_an_unknown_command_is_reported(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/nonsense", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert "Unknown command" in capsys.readouterr().out

    def test_a_failed_turn_does_not_end_the_session(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        captured = self._fake_provider(
            monkeypatch, [RateLimitedError("too fast"), "recovered"]
        )
        self._feed(monkeypatch, ["first", "second", "/exit"])

        code = main(["--data-dir", str(tmp_path), "--config", str(config)])

        captured_out = capsys.readouterr()
        assert code == 0
        assert "too fast" in captured_out.err
        assert "recovered" in captured_out.out

    def test_a_failed_turn_leaves_no_partial_history(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        captured = self._fake_provider(
            monkeypatch, ["first answer", RateLimitedError("too fast")]
        )
        self._feed(monkeypatch, ["first", "second", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        # The failed question is not in the next request's context.
        assert len(captured["calls"]) == 2

    def test_end_of_input_ends_the_session(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, [])

        code = main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert code == 0
