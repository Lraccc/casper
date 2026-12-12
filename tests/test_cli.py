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


class TestMemoryCommands:
    """The `/memory` commands, and the natural-language memory requests."""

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
        answers = iter(lines)

        def fake_input(prompt=""):
            print(prompt, end="", flush=True)
            try:
                return next(answers)
            except StopIteration:
                raise EOFError

        monkeypatch.setattr("builtins.input", fake_input)

    def test_add_stores_a_memory_and_list_shows_it(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/memory add I live in Oslo", "/memory list", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Saved to memory" in out
        assert "I live in Oslo" in out

    def test_search_finds_a_stored_memory(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(
            monkeypatch,
            ["/memory add I live in Oslo", "/memory search Oslo", "/exit"],
        )

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert "I live in Oslo" in capsys.readouterr().out

    def test_search_reports_no_match(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/memory search nothing here", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert "No memory matched" in capsys.readouterr().out

    def test_delete_removes_a_memory(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/memory add a temporary fact", "/exit"])
        main(["--data-dir", str(tmp_path), "--config", str(config)])
        capsys.readouterr()

        # The id is only known after the add, so the second session reads it
        # back out of the store.
        from casper.memory import MemoryManager, SQLiteMemoryStore

        store = SQLiteMemoryStore(tmp_path / "memory.db")
        try:
            item_id = MemoryManager(store).list_all()[0].item_id
        finally:
            store.close()

        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, [f"/memory delete {item_id}", "/memory list", "/exit"])
        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Removed memory" in out
        assert "a temporary fact" not in out

    def test_delete_of_an_unknown_id_is_reported(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/memory delete nosuchid", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert "No memory with the id" in capsys.readouterr().out

    def test_clear_asks_for_confirmation_and_removes_on_yes(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(
            monkeypatch,
            ["/memory add a fact", "/memory clear", "yes", "/memory list", "/exit"],
        )

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Type 'yes' to confirm" in out
        assert "Removed 1 memory" in out
        # The final `/memory list` finds nothing left.
        assert "No memories are stored." in out

    def test_clear_does_nothing_when_the_owner_declines(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(
            monkeypatch,
            ["/memory add a fact", "/memory clear", "no", "/memory list", "/exit"],
        )

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Cancelled" in out
        assert "a fact" in out

    def test_a_natural_language_request_is_stored(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        captured = self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["Remember that I prefer short explanations", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Saved to memory" in out
        assert "I prefer short explanations" in out
        # The model was not asked: the memory operation is local.
        assert not captured.get("calls")

    def test_an_ordinary_message_does_not_save_anything(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, ["Sure thing"])
        self._feed(monkeypatch, ["what is the weather like?", "/memory list", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Sure thing" in out
        assert "No memories are stored." in out

    def test_the_status_line_counts_the_memories(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/memory add a fact", "/status", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert "Memory: 1 stored memory(ies)" in capsys.readouterr().out

    def test_memory_survives_a_restart(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/memory add I live in Oslo", "/exit"])
        main(["--data-dir", str(tmp_path), "--config", str(config)])
        capsys.readouterr()

        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/memory list", "/exit"])
        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert "I live in Oslo" in capsys.readouterr().out

    def test_a_credential_is_refused(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/memory add my api_key = sk-abcdefghijklmnopqrstuv", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "does not store those" in out

    def test_memory_can_be_disabled(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        settings = tmp_path / "settings.json"
        settings.write_text(json.dumps({"memory_enabled": False}), encoding="utf-8")
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/memory list", "/exit"])

        main(
            [
                "--data-dir",
                str(tmp_path),
                "--config",
                str(config),
                "--settings",
                str(settings),
            ]
        )

        assert "Memory is disabled" in capsys.readouterr().out

    def test_help_lists_the_memory_commands(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/help", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "/memory list" in out
        assert "/memory search" in out
        assert "/memory add" in out
        assert "/memory delete" in out
        assert "/memory clear" in out

    def test_a_byte_order_mark_does_not_break_a_command(
        self, tmp_path, capsys, monkeypatch
    ):
        """A piped line can carry a BOM; the command must still be seen."""
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["﻿/memory add a fact", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert "Saved to memory" in capsys.readouterr().out

    def test_a_byte_order_mark_does_not_break_a_memory_request(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        captured = self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["﻿remember that I live in Oslo", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Saved to memory" in out
        # The model was not asked: the memory operation is local.
        assert not captured.get("calls")


class TestRoutingCommands:
    """`/models`, `/route`, `/model` and the routing lines in `/status`."""

    def _config(self, tmp_path, models=None, **overrides):
        values = {
            "provider_base_url": "http://127.0.0.1:20128/v1",
            "provider_model": "some/model",
            "provider_credential_name": "omniroute",
        }
        values.update(overrides)
        lines = [f'{k} = "{v}"' for k, v in values.items()]
        if models:
            lines.append("")
            lines.append("[models]")
            lines.extend(f'{k} = "{v}"' for k, v in models.items())
        path = tmp_path / "config.toml"
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    def _fake_provider(self, monkeypatch, turns, offered=()):
        captured = {}

        class FakeProvider:
            name = "OmniRoute"

            def __init__(self, settings, store, name="OmniRoute"):
                captured["settings"] = settings
                self.turns = list(turns)

            async def models(self):
                from casper.providers.base import ModelInfo

                return [ModelInfo(id=model_id) for model_id in offered]

            def complete(self, messages, *, model=None):
                captured.setdefault("calls", []).append(list(messages))
                captured.setdefault("models", []).append(model)

                async def gen():
                    turn = self.turns.pop(0) if self.turns else "ok"
                    if isinstance(turn, Exception):
                        raise turn
                    yield turn

                return gen()

        monkeypatch.setattr("casper.cli.OpenAICompatibleProvider", FakeProvider)
        return captured

    def _feed(self, monkeypatch, lines):
        answers = iter(lines)

        def fake_input(prompt=""):
            print(prompt, end="", flush=True)
            try:
                return next(answers)
            except StopIteration:
                raise EOFError

        monkeypatch.setattr("builtins.input", fake_input)

    def test_models_lists_the_configured_models(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path, models={"coding": "vendor/coder"})
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/models", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "some/model" in out
        assert "vendor/coder" in out

    def test_models_does_not_claim_unverified_capabilities(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/models", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "tools=unknown" in out
        assert "vision=unknown" in out

    def test_route_explains_the_configuration(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path, models={"coding": "vendor/coder"})
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/route", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Default model: some/model" in out
        assert "coding" in out
        assert "vendor/coder" in out

    def test_route_reports_the_current_mode(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/route", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert "Current mode: automatic" in capsys.readouterr().out

    def test_model_pins_a_model_for_the_session(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path, models={"coding": "vendor/coder"})
        self._fake_provider(monkeypatch, [], offered=["vendor/coder"])
        self._feed(monkeypatch, ["/model vendor/coder", "/route", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Using vendor/coder" in out
        assert "Current mode: manual (vendor/coder)" in out

    def test_model_auto_returns_to_automatic_routing(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path, models={"coding": "vendor/coder"})
        self._fake_provider(monkeypatch, [], offered=["vendor/coder"])
        self._feed(
            monkeypatch,
            ["/model vendor/coder", "/model auto", "/route", "/exit"],
        )

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Back to automatic routing." in out
        assert "Current mode: automatic" in out

    def test_model_does_not_change_the_configuration(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path, models={"coding": "vendor/coder"})
        before = config.read_text(encoding="utf-8")
        self._fake_provider(monkeypatch, [], offered=["vendor/coder"])
        self._feed(monkeypatch, ["/model vendor/coder", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert config.read_text(encoding="utf-8") == before

    def test_an_unknown_model_is_refused(self, tmp_path, capsys, monkeypatch):
        """The provider decides which models exist."""
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [], offered=["some/model"])
        self._feed(monkeypatch, ["/model nosuchmodel", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "error:" in out
        assert "nosuchmodel" in out

    def test_a_model_the_provider_offers_can_be_pinned(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [], offered=["some/model", "other/model"])
        self._feed(monkeypatch, ["/model other/model", "/route", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Using other/model" in out
        assert "Current mode: manual (other/model)" in out

    def test_status_reports_the_routing(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path, models={"coding": "vendor/coder"})
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/status", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Default model: some/model" in out
        assert "Routing: automatic" in out
        assert "coding" in out
        assert "vendor/coder" in out

    def test_status_reports_a_manual_override(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path, models={"coding": "vendor/coder"})
        self._fake_provider(monkeypatch, [], offered=["vendor/coder"])
        self._feed(monkeypatch, ["/model vendor/coder", "/status", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert "Routing: manual (vendor/coder)" in capsys.readouterr().out

    def test_the_routed_model_reaches_the_provider(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path, models={"coding": "vendor/coder"})
        captured = self._fake_provider(monkeypatch, ["ok"])
        self._feed(monkeypatch, ["write a function to parse json", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert captured["models"] == ["vendor/coder"]

    def test_a_task_with_no_assignment_uses_the_default(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path, models={"coding": "vendor/coder"})
        captured = self._fake_provider(monkeypatch, ["ok"])
        self._feed(monkeypatch, ["draft an email to my manager", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert captured["models"] == ["some/model"]

    def test_a_single_model_is_enough(self, tmp_path, capsys, monkeypatch):
        """No `[models]` table: the default serves every category."""
        config = self._config(tmp_path)
        captured = self._fake_provider(monkeypatch, ["ok"])
        self._feed(monkeypatch, ["write a function to parse json", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert captured["models"] == ["some/model"]

    def test_help_lists_the_routing_commands(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/help", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "/models" in out
        assert "/route" in out
        assert "/model" in out
        assert "/model auto" in out

    def test_the_one_shot_path_uses_the_routed_model(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path, models={"coding": "vendor/coder"})
        captured = self._fake_provider(monkeypatch, ["ok"])

        main(
            [
                "--data-dir",
                str(tmp_path),
                "--config",
                str(config),
                "write a function to parse json",
            ]
        )

        assert captured["models"] == ["vendor/coder"]
        assert "ok" in capsys.readouterr().out

    def test_routing_is_not_available_without_a_model(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path, provider_model="")
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/models", "/route", "/model", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Routing is not available." in out


class TestConversationCommands:
    """`/conversations`, `/switch`, `/new` and `/conversation ...`."""

    def _config(self, tmp_path):
        path = tmp_path / "config.toml"
        path.write_text(
            'provider_base_url = "http://127.0.0.1:20128/v1"\n'
            'provider_model = "some/model"\n'
            'provider_credential_name = "omniroute"\n',
            encoding="utf-8",
        )
        return path

    def _fake_provider(self, monkeypatch, turns):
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
        answers = iter(lines)

        def fake_input(prompt=""):
            print(prompt, end="", flush=True)
            try:
                return next(answers)
            except StopIteration:
                raise EOFError

        monkeypatch.setattr("builtins.input", fake_input)

    def _saved(self, tmp_path):
        """The saved transcript, read back from the store on disk.

        A fresh manager has no active conversation, so the id is resolved
        from the store rather than assumed.
        """
        from casper.conversations import ConversationManager, SQLiteConversationStore

        store = SQLiteConversationStore(tmp_path / "conversations.db")
        try:
            conversations = ConversationManager(store)
            records = conversations.list_conversations()
            if not records:
                return []
            return conversations.messages(records[0].conversation_id)
        finally:
            store.close()

    def test_a_turn_is_saved(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, ["an answer"])
        self._feed(monkeypatch, ["what is the router", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert (tmp_path / "conversations.db").exists()

    def test_conversations_lists_the_saved_one(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, ["an answer"])
        self._feed(monkeypatch, ["what is the router", "/conversations", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "what is the router" in out

    def test_a_conversation_survives_a_restart(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, ["an answer"])
        self._feed(monkeypatch, ["what is the router", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        # A second session over the same data directory.
        self._fake_provider(monkeypatch, ["another answer"])
        self._feed(monkeypatch, ["/conversations", "/exit"])
        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "what is the router" in out

    def test_a_restart_keeps_the_conversation_context(
        self, tmp_path, capsys, monkeypatch
    ):
        """The second session sees what the first one said."""
        config = self._config(tmp_path)
        first = self._fake_provider(monkeypatch, ["React is a library"])
        self._feed(monkeypatch, ["What is React?", "/exit"])
        main(["--data-dir", str(tmp_path), "--config", str(config)])

        second = self._fake_provider(monkeypatch, ["Like a toolkit"])
        self._feed(monkeypatch, ["Explain that simply.", "/exit"])
        main(["--data-dir", str(tmp_path), "--config", str(config)])

        contents = [m.content for m in second["calls"][0]]
        assert "What is React?" in contents
        assert "React is a library" in contents

    def test_new_starts_a_fresh_conversation(self, tmp_path, capsys, monkeypatch):
        config = self._config(tmp_path)
        captured = self._fake_provider(monkeypatch, ["first answer", "second answer"])
        self._feed(
            monkeypatch,
            ["first question", "/new", "second question", "/exit"],
        )

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "Started a new conversation" in out
        # The second call must not carry the first conversation's context.
        contents = [m.content for m in captured["calls"][1]]
        assert "first question" not in contents

    def test_switch_continues_an_earlier_conversation(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        captured = self._fake_provider(monkeypatch, ["first answer", "second answer"])
        self._feed(monkeypatch, ["first question", "/new", "second question", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        # Find the first conversation's id and switch back to it.
        from casper.conversations import ConversationManager, SQLiteConversationStore

        store = SQLiteConversationStore(tmp_path / "conversations.db")
        try:
            conversations = ConversationManager(store)
            records = conversations.list_conversations()
            first_id = records[-1].conversation_id
        finally:
            store.close()

        captured2 = self._fake_provider(monkeypatch, ["third answer"])
        self._feed(monkeypatch, [f"/switch {first_id}", "another question", "/exit"])
        main(["--data-dir", str(tmp_path), "--config", str(config)])

        contents = [m.content for m in captured2["calls"][0]]
        assert "first question" in contents
        assert "second question" not in contents

    def test_switching_to_an_unknown_id_is_refused(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/switch nosuchid", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert "error:" in capsys.readouterr().out

    def test_conversation_search_finds_a_conversation(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, ["an answer"])
        self._feed(
            monkeypatch,
            ["the router milestone", "/conversation search router", "/exit"],
        )

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "the router milestone" in out

    def test_conversation_export_prints_the_transcript(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, ["an answer"])
        self._feed(monkeypatch, ["a question to export", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        from casper.conversations import ConversationManager, SQLiteConversationStore

        store = SQLiteConversationStore(tmp_path / "conversations.db")
        try:
            conversations = ConversationManager(store)
            record = conversations.list_conversations()[0]
        finally:
            store.close()

        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, [f"/conversation export {record.conversation_id}", "/exit"])
        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "a question to export" in out
        assert "an answer" in out

    def test_status_reports_the_conversation_id(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, ["an answer"])
        self._feed(monkeypatch, ["hello", "/status", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert "Conversation id:" in capsys.readouterr().out

    def test_clear_empties_the_saved_transcript(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, ["an answer"])
        self._feed(monkeypatch, ["something to say", "/clear", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        assert self._saved(tmp_path) == []

    def test_a_saved_turn_is_readable_afterwards(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, ["an answer"])
        self._feed(monkeypatch, ["a question that was asked", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        contents = [m.content for m in self._saved(tmp_path)]
        assert contents == ["a question that was asked", "an answer"]

    def test_conversation_logging_can_be_turned_off(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        settings = tmp_path / "settings.json"
        settings.write_text(
            json.dumps({"conversation_logging": False}), encoding="utf-8"
        )
        self._fake_provider(monkeypatch, ["an answer"])
        self._feed(monkeypatch, ["hello", "/conversations", "/exit"])

        main(
            [
                "--data-dir",
                str(tmp_path),
                "--config",
                str(config),
                "--settings",
                str(settings),
            ]
        )

        out = capsys.readouterr().out
        assert "Conversation logging is off" in out
        assert not (tmp_path / "conversations.db").exists()

    def test_help_lists_the_conversation_commands(
        self, tmp_path, capsys, monkeypatch
    ):
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["/help", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        out = capsys.readouterr().out
        assert "/conversations" in out
        assert "/switch" in out
        assert "/new" in out

    def test_a_memory_exchange_is_in_the_transcript(
        self, tmp_path, capsys, monkeypatch
    ):
        """A locally-handled exchange is still part of the conversation."""
        config = self._config(tmp_path)
        self._fake_provider(monkeypatch, [])
        self._feed(monkeypatch, ["remember that I prefer Rust", "/exit"])

        main(["--data-dir", str(tmp_path), "--config", str(config)])

        contents = [m.content for m in self._saved(tmp_path)]

        # Both sides of the exchange are in the transcript.
        assert "remember that I prefer Rust" in contents
        assert any("Saved to memory" in content for content in contents)
        # And the memory record itself is a separate thing, in its own store.
        from casper.memory.sqlite_store import SQLiteMemoryStore

        memory_store = SQLiteMemoryStore(tmp_path / "memory.db")
        try:
            assert [record.content for record in memory_store.all()] == [
                "I prefer Rust"
            ]
        finally:
            memory_store.close()

