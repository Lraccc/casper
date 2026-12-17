/**
 * The store: one state, one reducer, one stream.
 *
 * The HUD holds no authoritative state. What is here is a projection of the
 * core's snapshot and the core's events, and the only writes are the
 * reducer over an event and the answer to a permission question.
 */

import { create } from "zustand";

import {
  answerPermission,
  getSnapshot,
  patchSettings,
  postChat,
  setToken,
} from "../api/client";
import { EventStream } from "../api/events";
import type { UserSettings } from "../api/types";
import {
  capMap,
  emptyState,
  fromSnapshot,
  reduce,
  type CoreEvent,
  type HudState,
} from "./reducer";

interface HudStore extends HudState {
  /** Read the snapshot, and replace the whole state with it. */
  refresh: () => Promise<void>;
  /** Fold one core event into the state. */
  apply: (event: CoreEvent) => void;
  /** Open the event stream, and keep it open. */
  connect: () => void;
  /** Close the event stream. */
  disconnect: () => void;
  /** Send a message to the core. */
  send: (text: string) => Promise<void>;
  /** Answer one permission question. */
  decide: (promptId: string, decision: "approved" | "denied") => Promise<void>;
  /** Change some settings. */
  updateSettings: (changes: Partial<UserSettings>) => Promise<void>;
  /** Report a failure to the owner. */
  setError: (message: string | null) => void;
}

let stream: EventStream | null = null;

export const useHud = create<HudStore>((set, get) => ({
  ...emptyState,

  refresh: async () => {
    try {
      const snapshot = await getSnapshot();
      set((state) => fromSnapshot(snapshot, state));
    } catch (cause) {
      set({
        error: cause instanceof Error ? cause.message : String(cause),
        connection: "reconnecting",
      });
    }
  },

  apply: (event) => {
    set((state) => reduce(state, event));
  },

  connect: () => {
    if (stream !== null) return;
    stream = new EventStream({
      onOpen: () => {
        // The stream carries deltas. A reconnect may have missed frames, so
        // the snapshot is read again rather than assumed continuous.
        void get().refresh();
      },
      onEvent: (event) => {
        get().apply(event.payload as CoreEvent);
      },
      onClose: () => {
        set({ connection: "reconnecting" });
      },
    });
    stream.start();
  },

  disconnect: () => {
    stream?.stop();
    stream = null;
  },

  send: async (text) => {
    const trimmed = text.trim();
    if (!trimmed) return;
    try {
      const { request_id } = await postChat(trimmed, get().conversation.active_id);
      // The core records a turn in the conversation store when the terminal
      // drives it, and it records the turn the HUD drives too. Until the
      // snapshot catches up, the HUD keeps its own copy: otherwise the
      // owner's message and the answer would both vanish from the chat
      // window the moment the request finished.
      set((state) => ({
        local: capMap({
          ...state.local,
          [request_id]: { request_id, user: trimmed, assistant: "" },
        }),
      }));
    } catch (cause) {
      set({
        error: cause instanceof Error ? cause.message : String(cause),
      });
    }
  },

  decide: async (promptId, decision) => {
    try {
      await answerPermission(promptId, decision);
    } catch (cause) {
      // The prompt stays on screen. It is removed by the `permission.decision`
      // event, and by nothing else: a failed POST must not look like an
      // answer.
      set({
        error: cause instanceof Error ? cause.message : String(cause),
      });
      throw cause;
    }
  },

  updateSettings: async (changes) => {
    try {
      const settings = await patchSettings(changes);
      set({ settings, error: null });
    } catch (cause) {
      set({
        error: cause instanceof Error ? cause.message : String(cause),
      });
    }
  },

  setError: (message) => set({ error: message }),
}));

/**
 * Read the token from the page's own URL, and keep it.
 *
 * The core prints a URL with the token in the *fragment*. A fragment is
 * never sent to the server, so it never lands in the server's log — and
 * a browser cannot put a header on a page navigation, so the fragment is
 * the only way the printed URL can load at all.
 *
 * The token goes into `sessionStorage` so a reload keeps working, and
 * the fragment is cleared from the address bar so it does not sit in the
 * history. A query parameter is also accepted, because a hand-typed URL
 * may use one; the fragment wins when both are present.
 */
export function takeTokenFromUrl(): string {
  const fragment = window.location.hash.replace(/^#/, "");
  const fragmentParams = new URLSearchParams(fragment);
  const fromFragment = fragmentParams.get("token");
  const queryParams = new URLSearchParams(window.location.search);
  const fromQuery = queryParams.get("token");
  const stored = window.sessionStorage.getItem("casper-token");
  const token = fromFragment ?? fromQuery ?? stored ?? "";
  if (!token) return "";

  setToken(token);
  window.sessionStorage.setItem("casper-token", token);

  // Clear the token from the address bar, whichever place it came from,
  // and keep whatever route the fragment named.
  fragmentParams.delete("token");
  const rest = fragmentParams.toString();
  const cleanFragment = rest ? `#${rest}` : "";
  queryParams.delete("token");
  const query = queryParams.toString();
  window.history.replaceState(
    {},
    "",
    `${window.location.pathname}${query ? `?${query}` : ""}${cleanFragment}`,
  );
  return token;
}
