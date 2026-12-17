/** The conversation browser: the list, and the open conversation's messages. */

import { useEffect, useState } from "react";

import { getConversation, getConversations } from "../../api/client";
import type { ConversationSummary } from "../../api/types";
import { Empty } from "../common/Empty";

export function ConversationBrowser() {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [messages, setMessages] = useState<Array<Record<string, unknown>>>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getConversations()
      .then(setConversations)
      .catch((cause: unknown) =>
        setError(cause instanceof Error ? cause.message : String(cause)),
      );
  }, []);

  const openConversation = async (id: string) => {
    setOpen(id);
    try {
      const data = await getConversation(id);
      setMessages(data.messages);
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  };

  return (
    <div className="grid grid-cols-1 sm:grid-cols-2">
      <div className="border-b border-slate-800 sm:border-b-0 sm:border-r">
        {conversations.length === 0 ? (
          <Empty>No conversations yet.</Empty>
        ) : (
          <ul className="divide-y divide-slate-800">
            {conversations.map((conversation) => (
              <li key={conversation.id}>
                <button
                  type="button"
                  onClick={() => void openConversation(conversation.id)}
                  className={
                    open === conversation.id
                      ? "block w-full px-4 py-2 text-left text-sm bg-slate-800 text-slate-100"
                      : "block w-full px-4 py-2 text-left text-sm text-slate-300 hover:bg-slate-900"
                  }
                >
                  <span className="block truncate">
                    {conversation.title || "(untitled)"}
                  </span>
                  <span className="block text-xs text-slate-600">
                    {conversation.started_at}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div>
        {error && (
          <p className="px-4 py-2 text-sm text-rose-400">{error}</p>
        )}
        {open === null ? (
          <Empty>Pick a conversation to read it.</Empty>
        ) : messages.length === 0 ? (
          <Empty>That conversation has no messages.</Empty>
        ) : (
          <ul className="divide-y divide-slate-800">
            {messages.map((message, index) => (
              <li key={index} className="px-4 py-2 text-sm">
                <p className="text-[10px] uppercase tracking-wide text-slate-500">
                  {String(message.role)}
                </p>
                <p className="whitespace-pre-wrap text-slate-200">
                  {String(message.content)}
                </p>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
