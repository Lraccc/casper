/**
 * The provider trace: what was actually sent to the model.
 *
 * ROADMAP Phase 7's Definition of Done asks for this — *"The UI shows what a
 * provider call sent, so nothing leaves the machine invisibly."* Without it a
 * surface would have to re-derive the outbound request from the conversation,
 * which is a second source of truth about what went out.
 *
 * **The core does the redacting.** `casper/core/provider_trace.py` masks
 * registered secret values and every credential-bearing key, and shows
 * message bodies on purpose — a message body is the owner's own
 * conversation, and masking it would defeat the point of the view. This
 * component re-implements nothing: it renders what the core sent.
 */

import { useEffect, useState } from "react";

import { getProviderCalls } from "../../api/client";
import type { ProviderCall } from "../../api/types";
import { Empty } from "../common/Empty";

interface ProviderTraceProps {
  /** The request to show, or every call when it is null. */
  requestId?: string | null;
}

/** The body of one message, as the core projected it. */
function messageBody(message: ProviderCall["messages"][number]): string {
  const content = message.content;
  if (typeof content === "string") return content;
  if (content === null || content === undefined) return "";
  return JSON.stringify(content, null, 2);
}

export function ProviderTrace({ requestId = null }: ProviderTraceProps) {
  const [calls, setCalls] = useState<ProviderCall[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    getProviderCalls(requestId ?? undefined)
      .then((data) => {
        if (live) setCalls(data);
      })
      .catch((cause: unknown) => {
        if (live) {
          setError(cause instanceof Error ? cause.message : String(cause));
        }
      });
    return () => {
      live = false;
    };
  }, [requestId]);

  if (error) {
    return <p className="px-4 py-2 text-sm text-rose-400">{error}</p>;
  }

  if (calls.length === 0) {
    return (
      <Empty>
        {requestId
          ? "No provider call was recorded for this request."
          : "No provider calls have been recorded yet."}
      </Empty>
    );
  }

  return (
    <ul className="divide-y divide-slate-800">
      {calls.map((call, index) => (
        <li
          key={`${call.request_id}-${index}`}
          className="px-4 py-3 text-sm"
          data-testid="provider-call"
        >
          <div className="flex flex-wrap items-baseline gap-x-2">
            <span className="font-semibold text-slate-200">{call.model}</span>
            {call.total_tokens !== null && (
              <span className="text-xs text-slate-500">
                {call.total_tokens} tokens
              </span>
            )}
            <code className="ml-auto text-[10px] text-slate-600">
              {call.request_id}
            </code>
          </div>

          {call.messages.length > 0 && (
            <ul className="mt-2 space-y-1">
              {call.messages.map((message, position) => (
                <li key={position} className="text-xs">
                  <span className="uppercase tracking-wide text-slate-500">
                    {message.role}
                  </span>
                  {messageBody(message) && (
                    <p className="mt-0.5 whitespace-pre-wrap break-words text-slate-300">
                      {messageBody(message)}
                    </p>
                  )}
                  {message.tool_calls.map((toolCall) => (
                    <p key={toolCall.id} className="mt-0.5 text-slate-400">
                      <code className="text-slate-300">{toolCall.name}</code>{" "}
                      {JSON.stringify(toolCall.arguments)}
                    </p>
                  ))}
                </li>
              ))}
            </ul>
          )}

          {call.tools.length > 0 && (
            <details className="mt-2">
              <summary className="cursor-pointer text-xs text-slate-500">
                {call.tools.length} tool schema
                {call.tools.length === 1 ? "" : "s"} offered
              </summary>
              <ul className="mt-1 space-y-1">
                {call.tools.map((tool, position) => {
                  const fn = (tool as { function?: { name?: string } }).function;
                  return (
                    <li key={position} className="text-xs text-slate-400">
                      <code className="text-slate-300">
                        {fn?.name ?? JSON.stringify(tool)}
                      </code>
                    </li>
                  );
                })}
              </ul>
            </details>
          )}
        </li>
      ))}
    </ul>
  );
}
