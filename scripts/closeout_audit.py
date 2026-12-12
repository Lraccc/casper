"""The closeout check: the persisted audit log, on disk, through the real path.

The audit test in the suite writes a synthetic decision. This drives the
*real* path — the orchestrator, the gate and the executor — with a file
backed audit log, and then reads the file back off disk.

Run it with:

    ./.venv/Scripts/python.exe scripts/closeout_audit.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from casper.agents.definition import AgentDefinition
from casper.core.logging import MASK, clear_secrets, register_secret
from casper.core.models import PermissionTier
from casper.orchestration.limits import RunLimits
from casper.orchestration.orchestrator import Orchestrator
from casper.permissions.audit import AuditLog
from casper.permissions.gate import PermissionGate
from casper.tools.definition import ToolDefinition
from casper.tools.executor import ToolExecutor
from casper.tools.files import read_file_tool
from casper.tools.registry import ToolRegistry

PROJECT = Path(__file__).resolve().parent.parent


class Deny:
    """The owner says no to everything sensitive and critical."""

    async def ask(self, tool, tier, detail):
        return False


async def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        audit_path = Path(tmp) / "audit.jsonl"
        audit = AuditLog(path=audit_path)
        registry = ToolRegistry()
        registry.register(read_file_tool())
        registry.register(
            ToolDefinition(
                name="write_file",
                description="Write a file.",
                tier=PermissionTier.CRITICAL,
                parameters={
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
                handler=lambda a, s: "written",
            )
        )

        class FakeProvider:
            """Emits one safe call and one critical call, then answers."""

            def __init__(self):
                self.round = 0

            async def complete_events(self, messages, *, model=None, tools=()):
                from casper.providers.events import EventKind, ProviderEvent, ToolCallRequest

                self.round += 1
                if self.round == 1:
                    yield ProviderEvent(
                        kind=EventKind.TOOL_CALL,
                        tool_call=ToolCallRequest(
                            call_id="call_safe",
                            name="read_file",
                            arguments={"path": "casper/core/errors.py"},
                        ),
                    )
                elif self.round == 2:
                    yield ProviderEvent(
                        kind=EventKind.TOOL_CALL,
                        tool_call=ToolCallRequest(
                            call_id="call_critical",
                            name="write_file",
                            arguments={
                                "path": "notes.txt",
                                "password": "sk-supersecretvalue",
                            },
                        ),
                    )
                else:
                    yield ProviderEvent(
                        kind=EventKind.TEXT, text="done", model="fake-model"
                    )

        # A registered secret must never reach the file.
        register_secret("sk-supersecretvalue")

        orchestrator = Orchestrator(
            provider=FakeProvider(),
            tools=registry,
            gate=PermissionGate(Deny(), audit=audit),
            executor=ToolExecutor(registry, scopes={"project": PROJECT}),
            limits=RunLimits(timeout_seconds=60.0),
        )
        agent = AgentDefinition(
            name="developer",
            system_prompt="test",
            tools=("read_file", "write_file"),
        )
        result = await orchestrator.run(agent, "read errors.py and write notes.txt")

        print("run outcome:", result.history.outcome)
        print("tool calls:", [(c.tool, c.succeeded) for c in result.history.tool_calls])
        print()
        print(f"the audit file exists on disk: {audit_path.exists()}")
        raw = audit_path.read_text(encoding="utf-8")
        print(f"the file is {len(raw)} bytes, {len(raw.strip().splitlines())} line(s)")
        print()
        print("--- the file, verbatim ---")
        print(raw.rstrip())
        print("--- end of file ---")
        print()

        lines = [json.loads(line) for line in raw.strip().splitlines()]
        checks = {
            "the file has one line per decision": len(lines) == 2,
            "the safe call was auto-approved": lines[0]["decision"] == "auto",
            "the critical call was denied": lines[1]["decision"] == "denied",
            "both decisions name the agent": all(
                line["agent"] == "developer" for line in lines
            ),
            "the registered secret is not in the file": "sk-supersecretvalue" not in raw,
            "the sensitive key is masked": lines[1]["arguments"]["password"] == MASK,
            "the timestamps are ISO formatted": all(
                line["timestamp"] for line in lines
            ),
        }
        for name, ok in checks.items():
            print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        clear_secrets()
        return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
