import { describe, expect, it } from "vitest";

import { emptyState, reduce } from "../src/state/reducer";

/**
 * The frames the real core publishes for one chat turn, captured from a
 * live `HudServer` driven by a `CentralIntelligence`-shaped stub.
 *
 * They are inlined rather than read from a file so the suite needs no
 * core, no network and no scratch file. The timestamps are the core's
 * own. Each frame arrives once: the intelligence layer is the only
 * emitter of them, and the HUD server forwards them down the stream.
 */
const FRAMES = [
  { type: "request.started", request_id: "r-1", ts: "2026-12-15T21:33:47.901923+00:00", data: { source: "text", conversation_id: null } },
  { type: "text.delta", request_id: "r-1", ts: "2026-12-15T21:33:47.902326+00:00", data: { delta: "Phase " } },
  { type: "text.delta", request_id: "r-1", ts: "2026-12-15T21:33:47.902384+00:00", data: { delta: "7 " } },
  { type: "text.delta", request_id: "r-1", ts: "2026-12-15T21:33:47.902421+00:00", data: { delta: "is " } },
  { type: "text.delta", request_id: "r-1", ts: "2026-12-15T21:33:47.902447+00:00", data: { delta: "next." } },
  { type: "request.finished", request_id: "r-1", ts: "2026-12-15T21:33:47.902474+00:00", data: { model: "m" } },
];

describe("the frames the real core publishes", () => {
  it("shows the answer once", () => {
    let state = emptyState;
    for (const frame of FRAMES) {
      if (frame.type === "request.finished") break;
      state = reduce(state, frame);
    }
    expect(state.streaming["r-1"]).toBe("Phase 7 is next.");
  });

  it("keeps the answer when the request finishes", () => {
    let state = emptyState;
    state = {
      ...state,
      local: { "r-1": { request_id: "r-1", user: "hello", assistant: "" } },
    };
    for (const frame of FRAMES) {
      state = reduce(state, frame);
    }
    expect(state.local["r-1"].assistant).toBe("Phase 7 is next.");
    expect(state.streaming["r-1"]).toBeUndefined();
  });
});
