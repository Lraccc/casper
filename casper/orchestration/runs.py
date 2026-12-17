"""The retained run history: the runs of this session, indexed by request.

`Orchestrator.run()` builds a `RunHistory` and hands it back in the
`RunResult`, but the intelligence layer keeps only the token counts and the
model that answered — the tool calls and the permission decisions are
dropped when the run ends. A surface that wants to show an agent monitor or
a request trace would then have to re-derive them, which is a second source
of truth about what happened.

So the core keeps them. The store is in memory for the life of the session:
the audit file already holds the durable record of every decision, and this
holds what was *grouped* by request — the thing the audit log cannot give
back on its own.

The retention is bounded, because a long session must not grow without
limit. The oldest run is dropped first.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .history import RunHistory

logger = logging.getLogger("casper.orchestration.runs")


@dataclass(slots=True)
class RunStore:
    """The runs of this session, newest last."""

    #: How many runs are kept. A hundred runs is a long session's worth of
    #: history and a small amount of memory.
    limit: int = 100
    _runs: dict[str, RunHistory] = field(default_factory=dict)

    def record(self, history: RunHistory) -> RunHistory:
        """Keep one run, indexed by its `request_id`.

        A run with no `request_id` is not indexed — there is no way to look
        it up — but it is still counted against the limit, so a session
        that somehow produced unindexed runs cannot grow forever.
        """
        key = history.request_id
        if key:
            self._runs[key] = history
        else:
            logger.debug(
                "a run without a request id was not indexed",
                extra={"context": {"agent": history.agent}},
            )
        while len(self._runs) > self.limit:
            oldest = next(iter(self._runs))
            del self._runs[oldest]
        return history

    def get(self, request_id: str) -> RunHistory | None:
        """One run, by its `request_id`."""
        return self._runs.get(request_id)

    def recent(self, limit: int | None = None) -> list[RunHistory]:
        """The runs, oldest first."""
        runs = list(self._runs.values())
        if limit is not None:
            runs = runs[-limit:]
        return runs

    def for_request(self, request_id: str) -> list[RunHistory]:
        """The runs of one request. Usually exactly one."""
        run = self._runs.get(request_id)
        return [run] if run is not None else []

    def clear(self) -> None:
        """Forget every run."""
        self._runs.clear()


__all__ = ["RunStore"]
