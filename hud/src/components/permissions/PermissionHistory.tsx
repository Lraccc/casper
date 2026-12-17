/** The decisions that have already been made. */

import { useHud } from "../../state/store";
import { Empty } from "../common/Empty";

export function PermissionHistory() {
  const history = useHud((state) => state.permissionHistory);

  if (history.length === 0) {
    return <Empty>No decisions have been recorded yet.</Empty>;
  }

  return (
    <ul className="divide-y divide-slate-800">
      {history.map((entry, index) => (
        <li
          key={`${entry.timestamp}-${index}`}
          className="flex flex-wrap items-baseline gap-x-2 gap-y-1 px-4 py-2 text-sm"
        >
          <span
            className={
              entry.decision === "approved" || entry.decision === "auto"
                ? "text-emerald-400"
                : entry.decision === "timed_out"
                  ? "text-amber-400"
                  : "text-rose-400"
            }
          >
            {entry.decision}
          </span>
          <code className="text-slate-200">{entry.tool}</code>
          <span className="text-xs text-slate-500">[{entry.tier}]</span>
          {entry.agent && (
            <span className="text-xs text-slate-500">by {entry.agent}</span>
          )}
          <span className="ml-auto text-xs text-slate-600">
            {entry.timestamp}
          </span>
        </li>
      ))}
    </ul>
  );
}
