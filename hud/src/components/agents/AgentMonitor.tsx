/** The agent monitor: the runs, their tool calls and their decisions. */

import { useState } from "react";

import { useHud } from "../../state/store";
import { Empty } from "../common/Empty";
import { ProviderTrace } from "./ProviderTrace";

export function AgentMonitor() {
  const runs = useHud((state) => state.runs);
  // The request whose provider trace is open. The monitor already knows the
  // request id, so the trace is one click away from the run it belongs to.
  const [traced, setTraced] = useState<string | null>(null);

  if (runs.length === 0) {
    return <Empty>No runs have been recorded yet.</Empty>;
  }

  return (
    <ul className="divide-y divide-slate-800">
      {runs.map((run) => (
        <li key={run.request_id} className="px-4 py-3 text-sm">
          <div className="flex flex-wrap items-baseline gap-x-2">
            <span className="font-semibold text-slate-200">
              {run.agent || "unknown agent"}
            </span>
            <span className="text-xs text-slate-500">{run.model}</span>
            <span className="text-xs text-slate-500">
              answered by {run.answered_by || "unknown"}
            </span>
            {run.seconds !== null && (
              <span className="text-xs text-slate-500">{run.seconds}s</span>
            )}
            {run.total_tokens !== null && (
              <span className="text-xs text-slate-500">
                {run.total_tokens} tokens
              </span>
            )}
            <code className="ml-auto text-[10px] text-slate-600">
              {run.request_id}
            </code>
          </div>

          <button
            type="button"
            onClick={() =>
              setTraced(traced === run.request_id ? null : run.request_id)
            }
            className="mt-1 text-xs text-slate-500 underline hover:text-slate-300"
          >
            {traced === run.request_id
              ? "hide the provider trace"
              : "show the provider trace"}
          </button>

          {traced === run.request_id && (
            <div className="mt-2 rounded border border-slate-800">
              <ProviderTrace requestId={run.request_id} />
            </div>
          )}

          {run.tool_calls.length > 0 && (
            <ul className="mt-2 space-y-1">
              {run.tool_calls.map((call) => (
                <li key={call.call_id} className="text-xs text-slate-400">
                  <code className="text-slate-300">{call.tool}</code>{" "}
                  {call.succeeded ? "done" : "failed"}
                  {call.error && <span className="text-rose-400"> — {call.error}</span>}
                </li>
              ))}
            </ul>
          )}

          {run.decisions.length > 0 && (
            <ul className="mt-2 space-y-1">
              {run.decisions.map((decision, index) => (
                <li key={index} className="text-xs text-slate-400">
                  <span
                    className={
                      decision.decision === "approved" ||
                      decision.decision === "auto"
                        ? "text-emerald-400"
                        : decision.decision === "timed_out"
                          ? "text-amber-400"
                          : "text-rose-400"
                    }
                  >
                    {decision.decision}
                  </span>{" "}
                  <code className="text-slate-300">{decision.tool}</code>{" "}
                  <span className="text-slate-600">[{decision.tier}]</span>
                </li>
              ))}
            </ul>
          )}
        </li>
      ))}
    </ul>
  );
}
