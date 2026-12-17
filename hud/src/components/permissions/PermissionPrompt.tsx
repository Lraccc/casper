/**
 * One permission question, and the two answers it may get.
 *
 * **The `detail` string is rendered verbatim, character for character.**
 * It is the target string the gate itself produced and is about to act on.
 * The panel never reconstructs a target from the arguments: the arguments
 * can be aliased, defaulted or normalised, and a panel that describes a
 * different action from the one the gate allows is a security failure.
 *
 * The panel has exactly two actions — Approve and Deny. There is no
 * auto-approve, no "remember my choice", no bulk approve, no tier change
 * and no timeout setting. The gate owns all of those.
 */

import { useEffect, useState } from "react";

import type { PendingPermission } from "../../api/types";
import { Button } from "../common/Button";

/** How long the gate waits. The countdown is advisory; the gate's clock counts. */
export const PROMPT_TIMEOUT_SECONDS = 60;

interface PermissionPromptProps {
  prompt: PendingPermission;
  onAnswer: (decision: "approved" | "denied") => void | Promise<void>;
}

export function PermissionPrompt({ prompt, onAnswer }: PermissionPromptProps) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [remaining, setRemaining] = useState(PROMPT_TIMEOUT_SECONDS);

  const counts =
    prompt.tier === "sensitive" || prompt.tier === "critical";

  useEffect(() => {
    if (!counts) return;
    setRemaining(PROMPT_TIMEOUT_SECONDS);
    const timer = setInterval(() => {
      setRemaining((value) => (value > 0 ? value - 1 : 0));
    }, 1000);
    return () => clearInterval(timer);
  }, [counts, prompt.prompt_id]);

  const answer = async (decision: "approved" | "denied") => {
    setBusy(true);
    setFailed(false);
    try {
      await onAnswer(decision);
    } catch {
      // The answer did not reach the core. The prompt stays exactly where
      // it is: it is removed by the `permission.decision` event, and by
      // nothing else.
      setFailed(true);
      setBusy(false);
    }
  };

  const critical = prompt.tier === "critical";

  return (
    <article
      data-testid="permission-prompt"
      className={
        critical
          ? "rounded border-2 border-rose-600 bg-rose-950/40 p-4"
          : "rounded border border-amber-500/60 bg-amber-950/20 p-4"
      }
    >
      <header className="mb-2 flex items-center justify-between gap-3">
        <span className="text-xs uppercase tracking-wide text-slate-400">
          permission needed
        </span>
        <span
          data-testid="permission-tier"
          className={
            critical
              ? "rounded bg-rose-700 px-2 py-0.5 text-xs font-bold uppercase text-white"
              : "rounded bg-amber-600 px-2 py-0.5 text-xs font-bold uppercase text-black"
          }
        >
          {prompt.tier}
        </span>
      </header>

      <p className="text-sm text-slate-300">
        CASPER wants to run{" "}
        <code className="rounded bg-slate-800 px-1 py-0.5 text-slate-100">
          {prompt.tool}
        </code>
      </p>

      {/* The target, verbatim. No transformation of any kind. */}
      <pre
        data-testid="permission-detail"
        className="mt-2 overflow-x-auto whitespace-pre-wrap break-all rounded border border-slate-700 bg-slate-900 p-3 font-mono text-sm text-slate-100"
      >
        {prompt.detail}
      </pre>

      <details className="mt-2">
        <summary className="cursor-pointer text-xs text-slate-400">
          Arguments — supplementary context, not the target
        </summary>
        <pre className="mt-1 overflow-x-auto whitespace-pre-wrap break-all rounded bg-slate-900 p-2 font-mono text-xs text-slate-400">
          {JSON.stringify(prompt.arguments, null, 2)}
        </pre>
      </details>

      {counts && (
        <p className="mt-2 text-xs text-slate-400">
          The gate closes this question in about {remaining}s. The countdown is
          advisory — the gate's clock is the one that counts, and a timeout is
          a denial.
        </p>
      )}

      {failed && (
        <p role="alert" className="mt-2 text-xs text-rose-300">
          The answer did not reach the core. This question is still pending.
        </p>
      )}

      <div className="mt-3 flex gap-2">
        <Button
          tone="approve"
          disabled={busy}
          onClick={() => void answer("approved")}
        >
          Approve
        </Button>
        <Button tone="deny" disabled={busy} onClick={() => void answer("denied")}>
          Deny
        </Button>
      </div>
    </article>
  );
}
