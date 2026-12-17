/** The audit view: every decision, and how many of each kind. */

import { useHud } from "../../state/store";
import { Empty } from "../common/Empty";

export function AuditView() {
  const summary = useHud((state) => state.auditSummary);
  const history = useHud((state) => state.permissionHistory);

  const counts = [
    ["approved", summary.approved],
    ["denied", summary.denied],
    ["auto", summary.auto],
    ["timed_out", summary.timed_out],
  ] as const;

  return (
    <div>
      <div className="grid grid-cols-2 gap-px border-b border-slate-800 bg-slate-800 sm:grid-cols-4">
        {counts.map(([kind, count]) => (
          <div key={kind} className="bg-slate-950 px-3 py-2">
            <p className="text-[10px] uppercase tracking-wide text-slate-500">
              {kind.replace("_", " ")}
            </p>
            <p className="text-lg font-semibold text-slate-100">{count ?? 0}</p>
          </div>
        ))}
      </div>
      {history.length === 0 ? (
        <Empty>No decisions have been recorded yet.</Empty>
      ) : (
        <ul className="divide-y divide-slate-800">
          {history.map((entry, index) => (
            <li
              key={`${entry.timestamp}-${index}`}
              className="px-4 py-2 text-sm"
            >
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="text-xs text-slate-600">
                  {entry.timestamp}
                </span>
                <span className="text-slate-200">{entry.decision}</span>
                <code className="text-slate-300">{entry.tool}</code>
                <span className="text-xs text-slate-500">[{entry.tier}]</span>
                {entry.agent && (
                  <span className="text-xs text-slate-500">
                    by {entry.agent}
                  </span>
                )}
              </div>
              {entry.reason && (
                <p className="mt-0.5 text-xs text-slate-500">{entry.reason}</p>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
