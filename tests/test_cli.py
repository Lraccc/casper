"""The CLI entry point — the first end-to-end path through CASPER."""

from __future__ import annotations

import json

import pytest

from casper.cli import main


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
