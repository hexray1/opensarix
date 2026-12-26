/**
 * opensarix — TypeScript SDK for Sarix, the open-source Sovereign
 * Screen Operator. Talks to the Sarix MCP server over stdio JSON-RPC.
 * Zero npm dependencies; Node built-ins only.
 */

export {
  SarixClient,
  SarixRpcError,
  SarixTimeoutError,
  SarixToolError,
  CLIENT_VERSION,
  DEFAULT_PROTOCOL_VERSION,
} from "./client.ts";

export type {
  ActionKind,
  AuditVerifyResult,
  DoResult,
  InitializeResult,
  PolicyDecision,
  PolicyTier,
  SarixClientOptions,
  ServerInfo,
  StopResult,
  ToolCallEnvelope,
  ToolDefinition,
} from "./types.ts";
