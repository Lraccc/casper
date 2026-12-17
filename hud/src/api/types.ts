/**
 * The core's JSON shapes, typed.
 *
 * Every type here mirrors what `casper/hud/server.py` actually returns.
 * The types are the HUD's main defence against contract drift: if the core
 * changes a shape, this file stops compiling.
 */

/** The four permission tiers, from `PermissionTier` in the core. */
export type PermissionTier = "safe" | "routine" | "sensitive" | "critical";

/** How a permission question was resolved, from `Decision` in the core. */
export type DecisionKind = "auto" | "approved" | "denied" | "timed_out";

/** Where a request came from. */
export type RequestSource = "text" | "voice" | "agent";

/** The voice subsystem's state. The HUD renders it; it never infers it. */
export type VoiceState =
  | "idle"
  | "listening"
  | "thinking"
  | "speaking"
  | "blocked";

/** A subsystem's health, from the `Health` enum in the core. */
export type HealthState =
  | "starting"
  | "up"
  | "degraded"
  | "down"
  | "stopped"
  | string;

/** One message in a conversation. */
export interface Message {
  id: string;
  role: string;
  content: string;
  timestamp: string;
  request_id: string | null;
}

/** The active conversation, as the chat window shows it. */
export interface Conversation {
  active_id: string | null;
  title: string;
  messages: Message[];
}

/** A permission question waiting for an answer. */
export interface PendingPermission {
  prompt_id: string;
  tool: string;
  tier: PermissionTier;
  detail: string;
  arguments: Record<string, unknown>;
  request_id: string | null;
  /**
   * Which surface the question is being asked on. A question on the
   * terminal surface carries no prompt id and cannot be answered from
   * here.
   */
  surface?: string;
}

/** One recorded decision, from the audit log. */
export interface AuditEntry {
  tool: string;
  tier: PermissionTier;
  decision: DecisionKind;
  agent: string;
  arguments: Record<string, unknown>;
  reason: string | null;
  timestamp: string;
  request_id: string;
  /** The question this decision settles, when it is known. */
  prompt_id?: string;
}

/** How many decisions of each kind. */
export interface AuditSummary {
  approved: number;
  denied: number;
  auto: number;
  timed_out: number;
  [key: string]: number;
}

/** One tool call, as recorded on a run. */
export interface ToolCallRecord {
  call_id: string;
  tool: string;
  agent: string;
  arguments: Record<string, unknown>;
  succeeded: boolean;
  error: string | null;
  seconds: number | null;
}

/** One decision, as recorded on a run. */
export interface RunDecision {
  tool: string;
  tier: PermissionTier;
  decision: DecisionKind;
  reason: string;
  agent: string;
  request_id: string;
  prompt_id?: string;
  timestamp: string;
}

/** One run of an agent. */
export interface RunSummary {
  request_id: string;
  agent: string;
  model: string;
  answered_by: string;
  seconds: number | null;
  succeeded: boolean | null;
  outcome: string | null;
  limit: string | null;
  total_tokens: number | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  tool_calls: ToolCallRecord[];
  decisions: RunDecision[];
}

/** One stored memory. */
export interface MemoryItem {
  id: string;
  content: string;
  kind: string;
  created: string;
  score?: number;
}

/** The voice subsystem's state, as the snapshot reports it. */
export interface VoiceStatus {
  state: VoiceState;
  available: boolean;
}

/** The owner-facing settings. */
export interface UserSettings {
  voice: string;
  voice_speed: number;
  wake_sensitivity: number;
  default_model: string | null;
  memory_enabled: boolean;
  conversation_logging: boolean;
  voice_enabled: boolean;
  push_to_talk: boolean;
  barge_in_enabled: boolean;
  [key: string]: unknown;
}

/** Everything the HUD needs to render cold. */
export interface Snapshot {
  server_time: string;
  health: Record<string, HealthState>;
  conversation: Conversation;
  permissions: {
    pending: PendingPermission[];
    recent: AuditEntry[];
  };
  agents: {
    recent_runs: RunSummary[];
  };
  memory: {
    items: MemoryItem[];
  };
  voice: VoiceStatus;
  audit_summary: AuditSummary;
  settings: UserSettings;
}

/** One conversation in the list. */
export interface ConversationSummary {
  id: string;
  title: string;
  started_at: string;
}

/** One outbound provider call, as the core projected it. */
export interface ProviderCall {
  request_id: string;
  model: string;
  messages: Array<{
    role: string;
    content: unknown;
    tool_calls: Array<{
      id: string;
      name: string;
      arguments: Record<string, unknown>;
    }>;
    tool_call_id: string;
  }>;
  tools: Array<Record<string, unknown>>;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
}

/** The success envelope. */
export interface OkEnvelope<T> {
  ok: true;
  data: T;
}

/** The error envelope. */
export interface ErrorEnvelope {
  ok: false;
  error: { code: string; message: string };
}

export type Envelope<T> = OkEnvelope<T> | ErrorEnvelope;

/** The envelope of one event frame from the stream. */
export interface EventEnvelope {
  type: string;
  request_id: string | null;
  ts: string;
  data: Record<string, unknown>;
}
