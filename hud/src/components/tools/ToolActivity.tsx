/** The live tool calls and refusals. */

import { useHud } from "../../state/store";
import { Empty } from "../common/Empty";

export function ToolActivity() {
  const tools = useHud((state) => state.tools);

  if (tools.length === 0) {
    return <Empty>No tools have run yet.</Empty>;
  }

  return (
    <ul className="divide-y divide-slate-800">
      {tools.map((call, index) => (
        <li key={`${call.ts}-${index}`} className="px-4 py-2 text-sm">
          <div className="flex flex-wrap items-baseline gap-x-2">
            <code className="text-slate-200">{call.tool}</code>
            {call.tier && (
              <span className="text-xs text-slate-500">[{call.tier}]</span>
            )}
            {call.agent && (
              <span className="text-xs text-slate-500">by {call.agent}</span>
            )}
            <span
              className={
                call.refused
                  ? "text-xs text-rose-400"
                  : call.succeeded
                    ? "text-xs text-emerald-400"
                    : "text-xs text-amber-400"
              }
            >
              {call.refused ? "refused" : call.succeeded ? "done" : "failed"}
            </span>
          </div>
          {call.detail && (
            <p className="mt-1 break-all font-mono text-xs text-slate-400">
              {call.detail}
            </p>
          )}
          {call.reason && (
            <p className="mt-1 text-xs text-rose-300">{call.reason}</p>
          )}
        </li>
      ))}
    </ul>
  );
}
