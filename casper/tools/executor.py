"""The tool executor: the one place a tool actually runs.

The executor takes a tool call, checks that the tool is registered, checks
that the arguments match the tool's schema, resolves the tool's scope, runs
it, and returns a structured result.

**It is not the permission gate.** The gate decides *whether* a tool may
run; the executor only runs what it is handed. It still refuses a tool it
does not know, because defence in depth is cheap here and the failure it
prevents — an unregistered tool running at all — is the one that matters
(D26).

**Nothing here raises for a tool's own failure.** A missing file, a bad
argument, a tool that raised: each comes back as a `ToolResult` the model
can read and recover from.

**A handler may be async.** A tool that reaches the network cannot block
the event loop, so `execute_async` awaits such a handler. The synchronous
`execute` refuses one, with a clear message rather than a coroutine object
nobody awaits.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..core.models import ToolCall, ToolResult
from .definition import ToolDefinition

logger = logging.getLogger("casper.tools.executor")

#: How much of a tool's output is handed back to the model. A tool that
#: produces a megabyte of text must not push it into the context window.
MAX_OUTPUT_CHARS = 20_000


@dataclass(slots=True)
class ToolExecutor:
    """Runs tools, and reports what happened.

    * `registry` — the tools that exist.
    * `scopes` — the scope names mapped to the directory each one means.
      A tool whose scope is not here cannot run: an unresolved scope is not
      a wider scope. A scope mapped to `None` is a scope with no directory —
      the network scope, for instance — and the tool is handed `None`.
    """

    registry: Any
    scopes: dict[str, Path | None] = field(default_factory=dict)
    max_output_chars: int = MAX_OUTPUT_CHARS

    def execute(self, call: ToolCall) -> ToolResult:
        """Run one tool call and report the outcome.

        This is the synchronous path, for a tool whose handler is
        synchronous. An async handler is refused here with a clear message.
        """
        prepared = self._prepare(call)
        if isinstance(prepared, ToolResult):
            return prepared

        definition, scope = prepared
        if inspect.iscoroutinefunction(definition.handler):
            return ToolResult(
                call_id=call.call_id,
                success=False,
                error=(
                    f"the tool {call.name!r} is asynchronous and must be run "
                    "with execute_async"
                ),
                recoverable=True,
            )
        try:
            output = definition.handler(call.arguments, scope)
        except Exception as exc:
            return self._failed(call, exc)
        return self._succeeded(call, output)

    async def execute_async(self, call: ToolCall) -> ToolResult:
        """Run one tool call, awaiting an async handler if there is one.

        A synchronous handler runs in a thread, so a slow file read does not
        stall the event loop the model call shares.
        """
        prepared = self._prepare(call)
        if isinstance(prepared, ToolResult):
            return prepared

        definition, scope = prepared
        try:
            if inspect.iscoroutinefunction(definition.handler):
                output = await definition.handler(call.arguments, scope)
            else:
                output = await asyncio.to_thread(
                    definition.handler, call.arguments, scope
                )
        except Exception as exc:
            return self._failed(call, exc)
        return self._succeeded(call, output)

    def _prepare(
        self, call: ToolCall
    ) -> tuple[ToolDefinition, Path | None] | ToolResult:
        """Everything that happens before the handler runs.

        Returns the definition and the resolved scope, or the result that
        ends the call.
        """
        definition = self.registry.get(call.name)
        if definition is None:
            logger.warning(
                "tool call for an unregistered tool was refused",
                extra={"context": {"tool": call.name, "agent": call.agent}},
            )
            return ToolResult(
                call_id=call.call_id,
                success=False,
                error=(
                    f"there is no tool called {call.name!r}. "
                    "Choose one of the tools you were given."
                ),
                recoverable=True,
            )

        problems = definition.validate(call.arguments)
        if problems:
            return ToolResult(
                call_id=call.call_id,
                success=False,
                error=(
                    f"the arguments for {call.name} are not right: "
                    + "; ".join(problems)
                ),
                recoverable=True,
            )

        scope, scope_error = self._resolve_scope(definition)
        if scope_error is not None:
            return ToolResult(
                call_id=call.call_id,
                success=False,
                error=scope_error,
                recoverable=True,
            )

        if definition.handler is None:
            return ToolResult(
                call_id=call.call_id,
                success=False,
                error=f"the tool {call.name!r} has nothing to run",
                recoverable=False,
            )

        return definition, scope

    def _failed(self, call: ToolCall, exc: Exception) -> ToolResult:
        """A tool that raised, as a result the model can read."""
        logger.warning(
            "tool failed",
            extra={
                "context": {
                    "tool": call.name,
                    "agent": call.agent,
                    "error": str(exc),
                }
            },
        )
        return ToolResult(
            call_id=call.call_id,
            success=False,
            error=f"the tool {call.name} failed: {exc}",
            recoverable=True,
        )

    def _succeeded(self, call: ToolCall, output: str) -> ToolResult:
        """A tool that ran, as a result the model can read."""
        return ToolResult(
            call_id=call.call_id,
            success=True,
            output=self._truncate(output),
        )

    def _resolve_scope(self, definition: ToolDefinition) -> tuple[Path | None, str | None]:
        """The directory a tool may work in, or the reason it cannot."""
        if not definition.scope:
            return None, None
        if definition.scope not in self.scopes:
            return None, (
                f"the scope {definition.scope!r} is not set up, "
                f"so {definition.name} cannot run"
            )
        base = self.scopes[definition.scope]
        if base is None:
            # A scope with no directory: the network scope, for instance.
            return None, None
        return Path(base).resolve(), None

    def scope_for(self, definition: ToolDefinition) -> Path | None:
        """The directory a tool would run in, or `None`.

        The approval prompt asks about what the tool will really do, so it
        needs the same directory the handler will get.
        """
        scope, error = self._resolve_scope(definition)
        return None if error is not None else scope

    def _truncate(self, output: str) -> str:
        """Keep the output within the limit, and say when it was cut."""
        if len(output) <= self.max_output_chars:
            return output
        cut = self.max_output_chars
        return (
            output[:cut]
            + f"\n\n[the output was truncated after {cut} characters]"
        )


#: What a tool's handler takes: the validated arguments, and the scope it
#: may work in (`None` for a tool that declares no scope).
ToolHandler = Callable[[dict[str, Any], Path | None], str]


__all__ = ["MAX_OUTPUT_CHARS", "ToolExecutor", "ToolHandler"]
