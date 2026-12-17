/** The chat window: the message list and the send box. */

import { Composer } from "./Composer";
import { MessageList } from "./MessageList";

export function ChatWindow() {
  return (
    <section
      aria-label="chat"
      className="flex h-full min-h-0 flex-col bg-slate-950"
    >
      <MessageList />
      <Composer />
    </section>
  );
}
