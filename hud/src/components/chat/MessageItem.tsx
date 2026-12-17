/** One message in the chat. */

import type { Message } from "../../api/types";
import { Fenced } from "../common/Fenced";

interface MessageItemProps {
  message: Message;
}

export function MessageItem({ message }: MessageItemProps) {
  const mine = message.role === "user";
  return (
    <li
      className={mine ? "flex justify-end" : "flex justify-start"}
      data-testid="message"
      data-role={message.role}
    >
      <div
        className={
          mine
            ? "max-w-[80%] rounded-lg rounded-br-sm bg-sky-900/60 px-3 py-2 text-sm text-slate-100"
            : "max-w-[90%] rounded-lg rounded-bl-sm bg-slate-800 px-3 py-2 text-sm text-slate-200"
        }
      >
        <p
          className={
            mine
              ? "mb-1 text-[10px] font-semibold uppercase text-sky-300"
              : "mb-1 text-[10px] font-semibold uppercase text-slate-500"
          }
        >
          {message.role}
        </p>
        <Fenced content={message.content} />
      </div>
    </li>
  );
}
