import { describe, expect, it } from "vitest";

import { MAX_ENTRIES, emptyState, fromSnapshot, reduce } from "../src/state/reducer";
import { criticalPrompt, snapshot } from "./fixtures";

describe("the event reducer", () => {
  it("appends a text delta to the streaming answer", () => {
    let state = fromSnapshot(snapshot);
    state = reduce(state, {
      type: "request.started",
      request_id: "r-900",
      ts: "2026-12-15T10:31:03Z",
      data: { source: "text", conversation_id: "c-8f21" },
    });
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-900",
      ts: "2026-12-15T10:31:04Z",
      data: { delta: "Phase 7" },
    });
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-900",
      ts: "2026-12-15T10:31:05Z",
      data: { delta: " is next." },
    });
    expect(state.streaming["r-900"]).toBe("Phase 7 is next.");
  });

  it("keeps two streams apart", () => {
    let state = emptyState;
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-1",
      ts: "t",
      data: { delta: "one" },
    });
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-2",
      ts: "t",
      data: { delta: "two" },
    });
    expect(state.streaming["r-1"]).toBe("one");
    expect(state.streaming["r-2"]).toBe("two");
  });

  it("clears the stream and records the metadata on request.finished", () => {
    let state = emptyState;
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-900",
      ts: "t",
      data: { delta: "done" },
    });
    state = reduce(state, {
      type: "request.finished",
      request_id: "r-900",
      ts: "t",
      data: {
        model: "free-model",
        routing_reason: "default",
        total_tokens: 812,
        seconds: 4.2,
        answered_by: "agent",
        agent: "researcher",
      },
    });
    expect(state.streaming["r-900"]).toBeUndefined();
    expect(state.lastRequest?.model).toBe("free-model");
    expect(state.lastRequest?.request_id).toBe("r-900");
  });

  it("adds a pending permission, once", () => {
    const event = {
      type: "permission.pending",
      request_id: "r-771",
      ts: "t",
      data: {
        prompt_id: "p-91",
        tool: "files.write",
        tier: "critical",
        detail: "the exact path",
        arguments: {},
      },
    };
    let state = reduce(emptyState, event);
    expect(state.pendingPermissions).toHaveLength(1);
    state = reduce(state, event);
    expect(state.pendingPermissions).toHaveLength(1);
  });

  it("removes a pending permission on the decision", () => {
    let state = emptyState;
    state = reduce(state, {
      type: "permission.pending",
      request_id: "r-771",
      ts: "t",
      data: { ...criticalPrompt },
    });
    state = reduce(state, {
      type: "permission.decision",
      request_id: "r-771",
      ts: "t",
      data: {
        prompt_id: "p-91",
        tool: "files.write",
        tier: "critical",
        decision: "approved",
        reason: "you said yes",
        agent: "writer",
      },
    });
    expect(state.pendingPermissions).toHaveLength(0);
    expect(state.permissionHistory).toHaveLength(1);
    expect(state.auditSummary.approved).toBe(1);
  });

  it("removes only the question the decision answered", () => {
    // Two questions about the same tool on the same request. The decision
    // names the one it answered, so the other stays on the panel: matching
    // on the tool name instead would remove it, and the owner would
    // answer a question that is no longer on screen.
    let state = emptyState;
    for (const promptId of ["q-1", "q-2"]) {
      state = reduce(state, {
        type: "permission.pending",
        request_id: "r-771",
        ts: "t",
        data: {
          prompt_id: promptId,
          tool: "files.write",
          tier: "critical",
          detail: "the exact path",
          arguments: {},
        },
      });
    }
    expect(state.pendingPermissions).toHaveLength(2);
    state = reduce(state, {
      type: "permission.decision",
      request_id: "r-771",
      ts: "t",
      data: {
        prompt_id: "q-1",
        tool: "files.write",
        tier: "critical",
        decision: "approved",
        reason: "you said yes",
        agent: "writer",
      },
    });
    expect(state.pendingPermissions).toHaveLength(1);
    expect(state.pendingPermissions[0].prompt_id).toBe("q-2");
  });

  it("records a tool call and a refusal", () => {
    let state = emptyState;
    state = reduce(state, {
      type: "tool.call",
      request_id: "r-1",
      ts: "t",
      data: {
        tool: "files.read",
        tier: "safe",
        agent: "reader",
        detail: "C:/projects/casper",
        arguments: {},
        succeeded: true,
      },
    });
    state = reduce(state, {
      type: "tool.refused",
      request_id: "r-1",
      ts: "t",
      data: { tool: "files.write", reason: "not on the allowlist", agent: "reader" },
    });
    expect(state.tools).toHaveLength(2);
    expect(state.tools[0].succeeded).toBe(true);
    expect(state.tools[1].refused).toBe(true);
  });

  it("updates the health and the voice state", () => {
    let state = emptyState;
    state = reduce(state, {
      type: "subsystem.health",
      request_id: null,
      ts: "t",
      data: { name: "voice", health: "down" },
    });
    state = reduce(state, {
      type: "voice.state",
      request_id: null,
      ts: "t",
      data: { state: "listening" },
    });
    expect(state.health.voice).toBe("down");
    expect(state.voice.state).toBe("listening");
  });

  it("ignores an event it does not know about", () => {
    const state = fromSnapshot(snapshot);
    const next = reduce(state, {
      type: "something.new",
      request_id: null,
      ts: "t",
      data: { whatever: true },
    });
    expect(next).toBe(state);
  });

  it("keeps every delta the core publishes", () => {
    // The core emits `text.delta` from the intelligence layer only, so
    // every fragment arrives once and must be kept.
    let state = emptyState;
    state = reduce(state, {
      type: "request.started",
      request_id: "r-1",
      ts: "t1",
      data: {},
    });
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-1",
      ts: "t2",
      data: { delta: "Phase 7" },
    });
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-1",
      ts: "t3",
      data: { delta: " is next." },
    });
    expect(state.streaming["r-1"]).toBe("Phase 7 is next.");
  });

  it("keeps a genuine repeat of the same delta", () => {
    // Two fragments with the same text and the same timestamp are not a
    // duplicate: a model really can send the same fragment twice.
    let state = emptyState;
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-1",
      ts: "t1",
      data: { delta: "ha" },
    });
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-1",
      ts: "t1",
      data: { delta: "ha" },
    });
    expect(state.streaming["r-1"]).toBe("haha");
  });

  it("keeps every delta when the core announces a request only once", () => {
    // A core that stops doubling its frames must not lose text.
    let state = emptyState;
    state = reduce(state, {
      type: "request.started",
      request_id: "r-1",
      ts: "t1",
      data: {},
    });
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-1",
      ts: "t2",
      data: { delta: "ha" },
    });
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-1",
      ts: "t3",
      data: { delta: "ha" },
    });
    expect(state.streaming["r-1"]).toBe("haha");
  });

  it("ignores a permission question the terminal is asking", () => {
    const state = reduce(emptyState, {
      type: "permission.pending",
      request_id: "r-771",
      ts: "t",
      data: {
        tool: "files.write",
        tier: "critical",
        detail: "C:/projects/casper/secrets.env",
        arguments: {},
        surface: "terminal",
      },
    });
    expect(state.pendingPermissions).toHaveLength(0);
  });

  it("keeps the turn the HUD sent after the request finishes", () => {
    let state = emptyState;
    state = {
      ...state,
      local: { "r-1": { request_id: "r-1", user: "hello", assistant: "" } },
    };
    state = reduce(state, {
      type: "request.started",
      request_id: "r-1",
      ts: "t1",
      data: {},
    });
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-1",
      ts: "t2",
      data: { delta: "hi there" },
    });
    state = reduce(state, {
      type: "request.finished",
      request_id: "r-1",
      ts: "t3",
      data: {},
    });
    expect(state.local["r-1"].assistant).toBe("hi there");
    expect(state.streaming["r-1"]).toBeUndefined();
  });

  it("keeps the local turns across a snapshot refresh", () => {
    let state = emptyState;
    state = {
      ...state,
      local: { "r-1": { request_id: "r-1", user: "hello", assistant: "hi" } },
    };
    const next = fromSnapshot(snapshot, state);
    expect(next.local["r-1"].user).toBe("hello");
  });

  it("drops a local turn the snapshot now holds", () => {
    // The core records the turn the HUD drove, with its request id. Once
    // the snapshot holds it, the local copy would show the same turn
    // twice.
    let state = emptyState;
    state = {
      ...state,
      local: { "r-771": { request_id: "r-771", user: "hello", assistant: "hi" } },
    };
    const next = fromSnapshot(snapshot, state);
    expect(next.local["r-771"]).toBeUndefined();
  });

  it("keeps the growing lists bounded", () => {
    // A long session must not hold every tool call and every decision
    // for ever: the core's snapshot holds the real history.
    let state = emptyState;
    for (let index = 0; index < MAX_ENTRIES + 50; index += 1) {
      state = reduce(state, {
        type: "tool.call",
        request_id: `r-${index}`,
        ts: `t${index}`,
        data: { tool: "files.read", tier: "safe", agent: "reader" },
      });
      state = reduce(state, {
        type: "permission.decision",
        request_id: `r-${index}`,
        ts: `t${index}`,
        data: {
          tool: "files.write",
          tier: "critical",
          decision: "approved",
          agent: "writer",
        },
      });
    }
    expect(state.tools).toHaveLength(MAX_ENTRIES);
    expect(state.permissionHistory).toHaveLength(MAX_ENTRIES);
    // The oldest are the ones that go.
    expect(state.tools[0].request_id).toBe("r-50");
    expect(state.permissionHistory[0].request_id).toBe("r-50");
  });
});
