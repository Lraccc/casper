/**
 * The one reducer over the core's events.
 *
 * Every piece of HUD state comes from the core's snapshot and the core's
 * events. The HUD holds no authoritative state and computes no decisions:
 * a `permission.decision` or a `request.finished` event is the only thing
 * that changes what the HUD shows.
 *
 * The reducer is a pure function, so the whole event vocabulary can be
 * tested without a browser and without a core.
 */

import type {
  AuditEntry,
  AuditSummary,
  Conversation,
  HealthState,
  MemoryItem,
  PendingPermission,
  RunSummary,
  Snapshot,
  UserSettings,
  VoiceState,
} from "../api/types";

/** One live tool call, as the tool-activity view shows it. */
export interface ToolActivity {
  tool: string;
  tier: string;
  agent: string;
  detail: string;
  arguments: Record<string, unknown>;
  succeeded: boolean;
  refused: boolean;
  reason: string;
  request_id: string | null;
  ts: string;
}

/**
 * How many entries the growing lists keep.
 *
 * The tool-activity list, the permission history and the pending local
 * turns all grow for as long as the page is open. Without a cap a long
 * session holds every entry in memory and renders every one of them, and
 * the oldest are the least interesting: the core's snapshot holds the
 * full history and can be asked for it again.
 */
export const MAX_ENTRIES = 200;

/**
 * Keep the last `MAX_ENTRIES` entries of a map, keyed by insertion order.
 *
 * The map's keys are request ids, and a request id is minted fresh each
 * time, so the insertion order is the order the turns happened in.
 */
export function capMap<T>(map: Record<string, T>): Record<string, T> {
  const entries = Object.entries(map);
  if (entries.length <= MAX_ENTRIES) return map;
  return Object.fromEntries(entries.slice(-MAX_ENTRIES));
}

/** The metadata of the last finished request. */
export interface LastRequest {
  request_id: string;
  model: string;
  routing_reason: string;
  total_tokens: number | null;
  seconds: number | null;
  answered_by: string;
  agent: string;
}

/** What the HUD remembers about one streaming request. */
export interface StreamMeta {
  /** The last delta kept for this request. */
  lastDelta: string;
  /** When that delta was published, as the core stamped it. */
  lastTs: string;
}

/**
 * A turn the HUD is showing that the core's snapshot has not given yet.
 *
 * The core records a turn in the conversation store when the terminal
 * drives it, and it records the turn the HUD drives too. Until the
 * snapshot catches up, the HUD keeps its own copy — otherwise the
 * owner's message and the answer would both vanish from the chat
 * window the moment the request finished.
 */
export interface LocalTurn {
  request_id: string;
  /** What the owner sent from this browser. */
  user: string;
  /** What came back over the stream. */
  assistant: string;
}

/** Everything the HUD shows. */
export interface HudState {
  health: Record<string, HealthState>;
  conversation: Conversation;
  pendingPermissions: PendingPermission[];
  permissionHistory: AuditEntry[];
  tools: ToolActivity[];
  runs: RunSummary[];
  memory: MemoryItem[];
  voice: { state: VoiceState; available: boolean };
  settings: UserSettings;
  auditSummary: AuditSummary;
  /** The stream that is currently streaming an answer, by `request_id`. */
  streaming: Record<string, string>;
  /** What the HUD remembers about each streaming request. */
  streamMeta: Record<string, StreamMeta>;
  /** The turns the snapshot has not caught up with yet. */
  local: Record<string, LocalTurn>;
  lastRequest: LastRequest | null;
  connection: "connecting" | "live" | "reconnecting";
  error: string | null;
}

/** The state before anything has been loaded. */
export const emptyState: HudState = {
  health: {},
  conversation: { active_id: null, title: "", messages: [] },
  pendingPermissions: [],
  permissionHistory: [],
  tools: [],
  runs: [],
  memory: [],
  voice: { state: "idle", available: false },
  settings: {} as UserSettings,
  auditSummary: { approved: 0, denied: 0, auto: 0, timed_out: 0 },
  streaming: {},
  streamMeta: {},
  local: {},
  lastRequest: null,
  connection: "connecting",
  error: null,
};

/**
 * What the HUD state looks like after the snapshot has been read.
 *
 * The snapshot replaces the state wholesale — it is the core's own truth.
 * A local turn is dropped once the snapshot holds it: the core records
 * the turn the HUD drove, with its `request_id`, so a turn that is in
 * both places would be shown twice.
 */
export function fromSnapshot(snapshot: Snapshot, state: HudState = emptyState): HudState {
  const recorded = new Set(
    snapshot.conversation.messages
      .map((message) => message.request_id)
      .filter((id): id is string => id !== null),
  );
  const local: Record<string, LocalTurn> = {};
  const kept = Object.entries(state.local).filter(
    ([requestId]) => !recorded.has(requestId),
  );
  // The oldest entries are the first to go: the core's conversation store
  // holds the real history, and a turn the snapshot never records is a
  // turn that will not be shown again.
  for (const [requestId, turn] of kept.slice(-MAX_ENTRIES)) {
    local[requestId] = turn;
  }
  return {
    ...emptyState,
    health: snapshot.health,
    conversation: snapshot.conversation,
    pendingPermissions: snapshot.permissions.pending,
    permissionHistory: snapshot.permissions.recent,
    runs: snapshot.agents.recent_runs,
    memory: snapshot.memory.items,
    voice: snapshot.voice,
    settings: snapshot.settings,
    auditSummary: snapshot.audit_summary,
    local,
    connection: "live",
    error: null,
  };
}

/** One event from the core, as the reducer sees it. */
export interface CoreEvent {
  type: string;
  request_id: string | null;
  ts: string;
  data: Record<string, unknown>;
}

function asString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asObject(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asNumber(value: unknown): number | null {
  return typeof value === "number" ? value : null;
}

/**
 * Reduce one event into the new state.
 *
 * An event the HUD does not know about is ignored rather than fatal: the
 * core's vocabulary may grow, and the HUD must not fall over when it does.
 */
export function reduce(state: HudState, event: CoreEvent): HudState {
  const data = event.data ?? {};

  switch (event.type) {
    case "request.started": {
      const requestId = event.request_id ?? "";
      if (!requestId) return state;
      // The intelligence layer is the only emitter of this event. The HUD
      // server forwards it down the stream; it does not publish its own.
      return {
        ...state,
        streaming: { ...state.streaming, [requestId]: "" },
        streamMeta: {
          ...state.streamMeta,
          [requestId]: { lastDelta: "", lastTs: event.ts },
        },
      };
    }

    case "text.delta": {
      const requestId = event.request_id ?? "";
      if (!requestId) return state;
      const delta = asString(data.delta);
      const current = state.streaming[requestId] ?? "";

      // The core publishes each delta once. A delta identical to the last
      // one kept, with the *same* timestamp, is a genuine repeat — a model
      // that really did send the same fragment twice — and is kept.
      return {
        ...state,
        streaming: { ...state.streaming, [requestId]: current + delta },
        streamMeta: {
          ...state.streamMeta,
          [requestId]: {
            lastDelta: delta,
            lastTs: event.ts,
          },
        },
      };
    }

    case "request.finished": {
      const requestId = event.request_id ?? "";
      if (!requestId) return state;
      const streaming = { ...state.streaming };
      const answer = streaming[requestId] ?? "";
      delete streaming[requestId];

      // The turn the owner sent from this browser is not in the core's
      // conversation store yet, so the HUD keeps it until the snapshot
      // catches up. Without this the answer vanishes when the request ends.
      const local = { ...state.local };
      const turn = local[requestId];
      if (turn !== undefined) {
        local[requestId] = { ...turn, assistant: answer || turn.assistant };
      }

      const streamMeta = { ...state.streamMeta };
      delete streamMeta[requestId];
      return {
        ...state,
        streaming,
        streamMeta,
        local,
        lastRequest: {
          request_id: requestId,
          model: asString(data.model),
          routing_reason: asString(data.routing_reason),
          total_tokens: asNumber(data.total_tokens),
          seconds: asNumber(data.seconds),
          answered_by: asString(data.answered_by),
          agent: asString(data.agent),
        },
      };
    }

    case "tool.call": {
      return {
        ...state,
        tools: [
          ...state.tools,
          {
            tool: asString(data.tool),
            tier: asString(data.tier),
            agent: asString(data.agent),
            detail: asString(data.detail),
            arguments: asObject(data.arguments),
            succeeded: data.succeeded === true,
            refused: false,
            reason: "",
            request_id: event.request_id,
            ts: event.ts,
          },
        ].slice(-MAX_ENTRIES),
      };
    }

    case "tool.refused": {
      return {
        ...state,
        tools: [
          ...state.tools,
          {
            tool: asString(data.tool),
            tier: "",
            agent: asString(data.agent),
            detail: "",
            arguments: {},
            succeeded: false,
            refused: true,
            reason: asString(data.reason),
            request_id: event.request_id,
            ts: event.ts,
          },
        ].slice(-MAX_ENTRIES),
      };
    }

    case "permission.pending": {
      const promptId = asString(data.prompt_id);
      // A question the terminal is asking is not the HUD's question. It
      // carries no prompt id, and the HUD cannot answer it: it has no card
      // to press a button on, and the answer would go to a prompt that
      // does not exist. The terminal owns that question.
      if (!promptId) return state;
      const prompt: PendingPermission = {
        prompt_id: promptId,
        tool: asString(data.tool),
        tier: asString(data.tier) as PendingPermission["tier"],
        detail: asString(data.detail),
        arguments: asObject(data.arguments),
        request_id: (event.request_id ?? null) as string | null,
        surface: asString(data.surface),
      };
      // A prompt that is already on screen is not added twice.
      if (state.pendingPermissions.some((p) => p.prompt_id === promptId)) {
        return state;
      }
      return {
        ...state,
        pendingPermissions: [...state.pendingPermissions, prompt],
      };
    }

    case "permission.decision": {
      // The decision is what removes the prompt. The HUD never removes it
      // because it posted an answer.
      //
      // The core names the question it answered, so the prompt is matched
      // on that id. Matching on the tool name instead would remove every
      // pending question about that tool, and a second question would
      // vanish from the panel without ever being answered.
      const promptId = asString(data.prompt_id);
      const pending = promptId
        ? state.pendingPermissions.filter((p) => p.prompt_id !== promptId)
        : state.pendingPermissions;
      const entry: AuditEntry = {
        tool: asString(data.tool),
        tier: asString(data.tier) as AuditEntry["tier"],
        decision: asString(data.decision) as AuditEntry["decision"],
        agent: asString(data.agent),
        arguments: {},
        reason: asString(data.reason),
        timestamp: event.ts,
        request_id: event.request_id ?? "",
      };
      const counts = { ...state.auditSummary };
      const kind = entry.decision;
      counts[kind] = (counts[kind] ?? 0) + 1;
      return {
        ...state,
        pendingPermissions: pending,
        permissionHistory: [...state.permissionHistory, entry].slice(-MAX_ENTRIES),
        auditSummary: counts,
      };
    }

    case "subsystem.health": {
      const name = asString(data.name);
      if (!name) return state;
      return {
        ...state,
        health: { ...state.health, [name]: asString(data.health) },
      };
    }

    case "voice.state": {
      const voiceState = asString(data.state, "idle") as VoiceState;
      return {
        ...state,
        voice: { ...state.voice, state: voiceState },
      };
    }

    default:
      return state;
  }
}
