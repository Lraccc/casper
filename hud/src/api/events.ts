/**
 * The event-stream subscriber.
 *
 * The core's stream is Server-Sent Events. The browser's native
 * `EventSource` cannot set a header, and the token travels in a header, so
 * this reads the stream with `fetch` and parses the frames itself. That is
 * a few dozen lines, and it is smaller than an SSE client library — and it
 * is the only way the stream can carry the token.
 *
 * A reconnect re-fetches the snapshot: the stream carries deltas, and a
 * client that missed frames cannot assume continuity.
 */

import type { EventEnvelope } from "./types";
import { streamUrl } from "./client";

/** One parsed frame, with the name the core gave it. */
export interface NamedEvent {
  name: string;
  payload: EventEnvelope;
}

/**
 * Parse the frames out of a chunk of stream text.
 *
 * A frame is `event: <name>` and one or more `data:` lines, ended by a
 * blank line. A frame that is not valid JSON is ignored rather than fatal:
 * one bad frame must not take the whole surface down.
 */
export function parseFrames(buffer: string): { events: NamedEvent[]; rest: string } {
  const events: NamedEvent[] = [];
  let rest = buffer;

  for (;;) {
    const boundary = rest.indexOf("\n\n");
    if (boundary === -1) break;
    const block = rest.slice(0, boundary);
    rest = rest.slice(boundary + 2);

    let name = "message";
    const dataLines: string[] = [];
    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) {
        name = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    if (dataLines.length === 0) continue;

    let payload: EventEnvelope;
    try {
      payload = JSON.parse(dataLines.join("\n")) as EventEnvelope;
    } catch {
      continue;
    }
    events.push({ name, payload });
  }

  return { events, rest };
}

/** What the subscriber needs from its owner. */
export interface StreamHandlers {
  /** Called for every frame that arrives. */
  onEvent: (event: NamedEvent) => void;
  /** Called when the stream opens. */
  onOpen: () => void;
  /** Called when the stream closes or fails. */
  onClose: () => void;
}

/**
 * A live subscription to the core's event stream.
 *
 * The stream reconnects on its own, and the owner is expected to re-read
 * the snapshot each time it opens.
 */
export class EventStream {
  private controller: AbortController | null = null;
  private stopped = false;
  private retry: ReturnType<typeof setTimeout> | null = null;

  constructor(private readonly handlers: StreamHandlers) {}

  /** Open the stream, and keep it open. */
  start(): void {
    this.stopped = false;
    void this.connect();
  }

  /** Close the stream, and do not reconnect. */
  stop(): void {
    this.stopped = true;
    if (this.retry !== null) {
      clearTimeout(this.retry);
      this.retry = null;
    }
    this.controller?.abort();
    this.controller = null;
  }

  private async connect(): Promise<void> {
    this.controller = new AbortController();
    try {
      const response = await fetch(streamUrl(), {
        headers: { Accept: "text/event-stream" },
        signal: this.controller.signal,
      });
      if (!response.ok || response.body === null) {
        this.scheduleReconnect();
        return;
      }
      this.handlers.onOpen();
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const { events, rest } = parseFrames(buffer);
        buffer = rest;
        for (const event of events) this.handlers.onEvent(event);
      }
    } catch {
      // A closed stream is normal: the core restarts, the owner sleeps, the
      // laptop wakes. The reconnect is below.
    }
    if (!this.stopped) this.scheduleReconnect();
  }

  private scheduleReconnect(): void {
    this.handlers.onClose();
    if (this.stopped) return;
    this.retry = setTimeout(() => {
      this.retry = null;
      void this.connect();
    }, 2000);
  }
}
