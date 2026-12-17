/** The memory browser: the list. */

import { useHud } from "../../state/store";
import { Empty } from "../common/Empty";

export function MemoryBrowser() {
  const memory = useHud((state) => state.memory);

  if (memory.length === 0) {
    return <Empty>Nothing has been remembered yet.</Empty>;
  }

  return (
    <ul className="divide-y divide-slate-800">
      {memory.map((item) => (
        <li key={item.id} className="px-4 py-2 text-sm">
          <p className="whitespace-pre-wrap text-slate-200">{item.content}</p>
          <p className="mt-1 text-xs text-slate-600">
            {item.kind} · {item.created}
          </p>
        </li>
      ))}
    </ul>
  );
}
