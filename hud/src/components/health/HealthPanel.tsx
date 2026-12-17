/** The health panel: the subsystems and their states. */

import { useHud } from "../../state/store";
import { Empty } from "../common/Empty";

const TONES: Record<string, string> = {
  up: "text-emerald-400",
  degraded: "text-amber-400",
  starting: "text-sky-400",
  down: "text-rose-400",
  stopped: "text-slate-500",
};

export function HealthPanel() {
  const health = useHud((state) => state.health);
  const entries = Object.entries(health);

  if (entries.length === 0) {
    return <Empty>No health report yet.</Empty>;
  }

  return (
    <ul className="divide-y divide-slate-800">
      {entries.map(([name, state]) => (
        <li
          key={name}
          className="flex items-baseline justify-between px-4 py-2 text-sm"
        >
          <span className="text-slate-200">{name}</span>
          <span className={TONES[state] ?? "text-slate-400"}>{state}</span>
        </li>
      ))}
    </ul>
  );
}
