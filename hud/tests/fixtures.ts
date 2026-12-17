/**
 * Fixtures: the JSON shapes, hand-written from the core's contract.
 *
 * Nothing here was captured from a live run, so the suite needs no core
 * and no network.
 */

import type { PendingPermission, Snapshot } from "../src/api/types";

/** One snapshot, with every key the core returns. */
export const snapshot: Snapshot = {
  server_time: "2026-12-15T10:31:02Z",
  health: { core: "up", voice: "up", memory: "degraded", providers: "up" },
  conversation: {
    active_id: "c-8f21",
    title: "Roadmap review",
    messages: [
      {
        id: "m-1",
        role: "user",
        content: "Summarise the roadmap",
        timestamp: "2026-12-15T10:30:00Z",
        request_id: "r-771",
      },
      {
        id: "m-2",
        role: "assistant",
        content: "Phase 7 is next.",
        timestamp: "2026-12-15T10:30:03Z",
        request_id: "r-771",
      },
    ],
  },
  permissions: {
    pending: [],
    recent: [
      {
        tool: "files.write",
        tier: "sensitive",
        decision: "approved",
        agent: "writer",
        arguments: {},
        reason: null,
        timestamp: "2026-12-15T10:29:41Z",
        request_id: "r-770",
      },
    ],
  },
  agents: {
    recent_runs: [
      {
        request_id: "r-770",
        agent: "researcher",
        model: "free-model",
        answered_by: "agent",
        seconds: 4.2,
        succeeded: true,
        outcome: "",
        limit: null,
        total_tokens: 812,
        prompt_tokens: 600,
        completion_tokens: 212,
        tool_calls: [],
        decisions: [],
      },
    ],
  },
  memory: {
    items: [
      {
        id: "mem-12",
        content: "Owner prefers Windows-first tooling",
        kind: "preference",
        created: "2026-12-01T08:00:00Z",
      },
    ],
  },
  voice: { state: "idle", available: true },
  audit_summary: { approved: 14, denied: 2, auto: 31, timed_out: 1 },
  settings: {
    voice: "am_michael",
    voice_speed: 1.0,
    wake_sensitivity: 0.7,
    default_model: "free-model",
    memory_enabled: true,
    conversation_logging: true,
    voice_enabled: false,
    push_to_talk: true,
    barge_in_enabled: false,
  },
};

/** A critical prompt, with a target that must survive verbatim. */
export const criticalPrompt: PendingPermission = {
  prompt_id: "p-91",
  tool: "files.write",
  tier: "critical",
  detail:
    'C:/projects/casper/"quoted"/secrets.env — the exact path, with spaces',
  arguments: { path: "C:/projects/casper/secrets.env", content: "***REDACTED***" },
  request_id: "r-771",
};

/** A sensitive prompt. */
export const sensitivePrompt: PendingPermission = {
  prompt_id: "p-92",
  tool: "web.fetch",
  tier: "sensitive",
  detail: "https://example.com/the exact query",
  arguments: { url: "https://example.com" },
  request_id: "r-772",
};
