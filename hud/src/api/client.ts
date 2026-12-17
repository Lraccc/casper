/**
 * The typed HTTP client.
 *
 * Every request carries the per-session token in the `X-Casper-Token`
 * header. The token never travels in a URL: a URL lands in the browser's
 * history and in the server's log. The one exception is the event stream,
 * where an `EventSource` cannot set a header — that one endpoint takes the
 * token as a query parameter, and it is read-only.
 */

import type {
  AuditEntry,
  AuditSummary,
  ConversationSummary,
  Envelope,
  MemoryItem,
  ProviderCall,
  RunSummary,
  Snapshot,
  UserSettings,
} from "./types";

/** The header the core checks the token in. */
export const TOKEN_HEADER = "X-Casper-Token";

/** An API call that failed, with the core's own error code. */
export class ApiError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
  }
}

/** Where the token lives for the life of the page. */
let token = "";

/**
 * Set the token every request will carry.
 *
 * It is held in memory only. A token in `localStorage` would outlive the
 * session and would be readable by any script that got injected into the
 * page; `sessionStorage` survives a reload, which is the one case worth
 * keeping.
 */
export function setToken(value: string): void {
  token = value;
}

export function getToken(): string {
  return token;
}

/**
 * The token for the event stream.
 *
 * The browser's `EventSource` cannot set a header, so this one endpoint
 * takes the token as a query parameter. It is the only place the token
 * appears in a URL.
 */
export function streamUrl(): string {
  return `/events?token=${encodeURIComponent(token)}`;
}

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
): Promise<T> {
  const headers: Record<string, string> = { [TOKEN_HEADER]: token };
  if (body !== undefined) headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (cause) {
    throw new ApiError("unavailable", String(cause), 0);
  }

  let payload: Envelope<T>;
  try {
    payload = (await response.json()) as Envelope<T>;
  } catch {
    throw new ApiError("internal", "the core sent no JSON", response.status);
  }

  if (!payload.ok) {
    throw new ApiError(payload.error.code, payload.error.message, response.status);
  }
  return payload.data;
}

/** Everything the HUD needs to render cold. */
export function getSnapshot(): Promise<Snapshot> {
  return request<Snapshot>("GET", "/api/snapshot");
}

/** The core's health report. */
export function getHealth(): Promise<Record<string, string>> {
  return request<Record<string, string>>("GET", "/api/health");
}

/** The current settings. */
export function getSettings(): Promise<UserSettings> {
  return request<UserSettings>("GET", "/api/settings");
}

/**
 * Change some settings.
 *
 * The core rejects a key it does not know, so the HUD sends only the keys
 * the owner actually changed.
 */
export function patchSettings(
  changes: Partial<UserSettings>,
): Promise<UserSettings> {
  return request<UserSettings>("PATCH", "/api/settings", changes);
}

/** The audit entries. */
export function getAudit(tool?: string): Promise<AuditEntry[]> {
  const query = tool ? `?tool=${encodeURIComponent(tool)}` : "";
  return request<AuditEntry[]>("GET", `/api/audit${query}`);
}

/** How many decisions of each kind. */
export function getAuditSummary(): Promise<AuditSummary> {
  return request<AuditSummary>("GET", "/api/audit/summary");
}

/** The runs of this session. */
export function getRuns(): Promise<RunSummary[]> {
  return request<RunSummary[]>("GET", "/api/runs");
}

/** One run, by its `request_id`. */
export function getRun(requestId: string): Promise<RunSummary> {
  return request<RunSummary>(
    "GET",
    `/api/runs/${encodeURIComponent(requestId)}`,
  );
}

/** The conversations. */
export function getConversations(): Promise<ConversationSummary[]> {
  return request<ConversationSummary[]>("GET", "/api/conversations");
}

/** One conversation's messages. */
export function getConversation(
  conversationId: string,
): Promise<{ id: string; messages: Array<Record<string, unknown>> }> {
  return request("GET", `/api/conversations/${encodeURIComponent(conversationId)}`);
}

/** The stored memories. */
export function getMemory(): Promise<MemoryItem[]> {
  return request<MemoryItem[]>("GET", "/api/memory");
}

/**
 * The provider calls of this session, optionally one request's calls.
 *
 * The filter travels as a query parameter, and the core reads it from
 * there — a GET has no body, so the query string is where its parameters
 * live.
 */
export function getProviderCalls(requestId?: string): Promise<ProviderCall[]> {
  const query = requestId ? `?request_id=${encodeURIComponent(requestId)}` : "";
  return request<ProviderCall[]>("GET", `/api/providers/calls${query}`);
}

/**
 * Send a message.
 *
 * The answer does not come back here — it arrives as `text.delta` events on
 * the stream. This returns the `request_id` that ties the two together.
 */
export function postChat(
  text: string,
  conversationId: string | null,
): Promise<{ request_id: string; conversation_id: string | null }> {
  return request("POST", "/api/chat", {
    text,
    conversation_id: conversationId,
    source: "text",
  });
}

/**
 * Answer one permission question.
 *
 * The decision is `approved` or `denied`, and nothing else — the endpoint
 * has no field for a tier, a timeout, or a preference, so it cannot carry
 * one.
 *
 * The prompt id goes in the path, as the endpoint's own name says, and in
 * the body as well. The core reads the path; sending both costs nothing
 * and the body carries the id the core's own reply will echo back.
 */
export function answerPermission(
  promptId: string,
  decision: "approved" | "denied",
): Promise<{ prompt_id: string; decision: string }> {
  return request(
    "POST",
    `/api/permissions/${encodeURIComponent(promptId)}/answer`,
    { decision, prompt_id: promptId },
  );
}
