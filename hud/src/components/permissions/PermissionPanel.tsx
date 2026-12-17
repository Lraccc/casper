/**
 * The pending permission questions.
 *
 * The panel is always in the layout: when a question arrives, it appears
 * without the owner having to go looking for it.
 */

import { useHud } from "../../state/store";
import { Empty } from "../common/Empty";
import { PermissionPrompt } from "./PermissionPrompt";

export function PermissionPanel() {
  const pending = useHud((state) => state.pendingPermissions);
  const decide = useHud((state) => state.decide);

  return (
    <section
      aria-label="permission panel"
      className="border-b border-slate-800 bg-slate-900/60"
    >
      <h2 className="px-4 pt-3 text-xs font-semibold uppercase tracking-wide text-slate-400">
        Approvals
        {pending.length > 0 && (
          <span className="ml-2 rounded bg-rose-700 px-1.5 py-0.5 text-[10px] font-bold text-white">
            {pending.length}
          </span>
        )}
      </h2>
      <div className="space-y-3 p-4">
        {pending.length === 0 ? (
          <Empty>Nothing is waiting for your approval.</Empty>
        ) : (
          pending.map((prompt) => (
            <PermissionPrompt
              key={prompt.prompt_id}
              prompt={prompt}
              onAnswer={(decision) => decide(prompt.prompt_id, decision)}
            />
          ))
        )}
      </div>
    </section>
  );
}
