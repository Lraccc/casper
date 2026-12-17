/** The message list, plus whatever is streaming right now. */

import { useEffect, useRef } from "react";

import { useHud } from "../../state/store";
import { Empty } from "../common/Empty";
import { Fenced } from "../common/Fenced";
import { MessageItem } from "./MessageItem";

export function MessageList() {
  const messages = useHud((state) => state.conversation.messages);
  const streaming = useHud((state) => state.streaming);
  const local = useHud((state) => state.local);
  const bottom = useRef<HTMLDivElement | null>(null);

  const pending = Object.entries(streaming).filter(([, text]) => text !== "");

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [messages.length, pending.length]);

  // The turns this browser sent and the core has not recorded yet.
  const own = Object.values(local).filter((turn) => turn.user !== "");

  if (messages.length === 0 && pending.length === 0 && own.length === 0) {
    return <Empty>No messages yet. Say something below.</Empty>;
  }

  return (
    <ul className="flex-1 space-y-2 overflow-y-auto p-4">
      {messages.map((message) => (
        <MessageItem key={message.id} message={message} />
      ))}
      {own.map((turn) => (
        <li
          key={`local-user-${turn.request_id}`}
          data-testid="local-user"
          className="flex justify-end"
        >
          <div className="max-w-[80%] rounded-lg rounded-br-sm bg-sky-900/60 px-3 py-2 text-sm text-slate-100">
            <p className="mb-1 text-[10px] font-semibold uppercase text-sky-300">
              user
            </p>
            <Fenced content={turn.user} />
          </div>
        </li>
      ))}
      {pending.map(([requestId, text]) => (
        <li
          key={requestId}
          data-testid="streaming"
          className="flex justify-start"
        >
          <div className="max-w-[90%] rounded-lg rounded-bl-sm bg-slate-800 px-3 py-2 text-sm text-slate-200">
            <p className="mb-1 text-[10px] font-semibold uppercase text-slate-500">
              assistant
            </p>
            <Fenced content={text} />
          </div>
        </li>
      ))}
      {own
        .filter((turn) => turn.assistant !== "")
        .map((turn) => (
          <li
            key={`local-assistant-${turn.request_id}`}
            data-testid="local-assistant"
            className="flex justify-start"
          >
            <div className="max-w-[90%] rounded-lg rounded-bl-sm bg-slate-800 px-3 py-2 text-sm text-slate-200">
              <p className="mb-1 text-[10px] font-semibold uppercase text-slate-500">
                assistant
              </p>
              <Fenced content={turn.assistant} />
            </div>
          </li>
        ))}
      <div ref={bottom} />
    </ul>
  );
}
