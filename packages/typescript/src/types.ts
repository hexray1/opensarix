/**
 * Wire types for the Sarix MCP server (`python3 -m sarix.cli mcp serve`).
 *
 * These mirror the payloads produced by `sarix/mcp_server.py` and the
 * modules behind it (core / policy / audit / killswitch). Payloads may
 * gain fields over time, so result types carry an index signature.
 */

/** Action kinds the policy engine knows about (unknown kinds fail closed). */
export type ActionKind =
  | "file_find"
  | "file_rename"
  | "file_read"
  | "file_write"
  | "file_list"
  | "file_delete"
  | "web_fetch"
  | "web_extract"
  | "mail_draft"
  | "mail_send"
  | "pay"
  | "stop"
  | "noop"
  // Allow any other string: the server answers fail-closed for unknowns.
  | (string & {});

/** Policy tiers, T0 (read-only) through T5 (hard-blocked). */
export type PolicyTier = "T0" | "T1" | "T2" | "T3" | "T4" | "T5" | (string & {});

export interface ServerInfo {
  name: string;
  version: string;
  [key: string]: unknown;
}

export interface InitializeResult {
  protocolVersion: string;
  capabilities: Record<string, unknown>;
  serverInfo: ServerInfo;
  [key: string]: unknown;
}

/** One entry from `tools/list`. */
export interface ToolDefinition {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
  [key: string]: unknown;
}

/** Raw MCP `tools/call` result envelope. */
export interface ToolCallEnvelope {
  content: Array<{ type: string; text?: string; [key: string]: unknown }>;
  structuredContent?: Record<string, unknown>;
  isError: boolean;
  [key: string]: unknown;
}

/** Result of `sarix_do` (SarixCore.do). */
export interface DoResult {
  ok: boolean;
  task: string;
  intent: Record<string, unknown>;
  plan: unknown[];
  steps: unknown[];
  seconds: number;
  summary: string;
  [key: string]: unknown;
}

/** Result of `sarix_policy_check` (PolicyEngine.decide + ok/kind). */
export interface PolicyDecision {
  ok: true;
  kind: string;
  allowed: boolean;
  tier: PolicyTier;
  needs_approval: boolean;
  reason: string;
  [key: string]: unknown;
}

/** Result of `sarix_audit_verify` (AuditLog.verify). */
export interface AuditVerifyResult {
  ok: boolean;
  count: number;
  /** Index of the first broken chain link, or null when the chain is intact. */
  broken_at: number | null;
  [key: string]: unknown;
}

/** Result of `sarix_stop` (kill switch tripped). */
export interface StopResult {
  ok: true;
  stopped: true;
  tripped: boolean;
  [key: string]: unknown;
}

export interface SarixClientOptions {
  /**
   * Command that starts the MCP server.
   * Default: "python3" (override e.g. with a venv python).
   */
  command?: string;
  /**
   * Arguments for the server command.
   * Default: ["-m", "sarix.cli", "mcp", "serve"].
   */
  args?: string[];
  /**
   * Working directory for the server process. The `sarix` Python package
   * must be importable from here (repo root, or anywhere if installed).
   * Default: process.cwd().
   */
  cwd?: string;
  /**
   * Extra environment variables for the server, merged over process.env.
   * Useful: SARIX_SANDBOX, SARIX_AUDIT_LOG, SARIX_KILLSWITCH.
   */
  env?: Record<string, string>;
  /** Per-request timeout in milliseconds. Default: 30000. */
  requestTimeoutMs?: number;
  /** MCP protocol version sent in `initialize`. Default: "2024-11-05". */
  protocolVersion?: string;
  /** Client name sent in `initialize`. Default: "opensarix-typescript". */
  clientName?: string;
  /** Client version sent in `initialize`. Default: package version. */
  clientVersion?: string;
}
