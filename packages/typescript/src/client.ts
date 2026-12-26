/**
 * SarixClient — talks to the Sarix MCP server over stdio.
 *
 * Transport: newline-delimited JSON-RPC 2.0 (the MCP stdio transport),
 * exactly what `python3 -m sarix.cli mcp serve` speaks. Node built-ins
 * only (`node:child_process`); zero npm dependencies.
 *
 *   const client = new SarixClient({ cwd: "/path/to/opensarix" });
 *   const decision = await client.policyCheck("pay");
 *   await client.close();
 *
 * The server process is spawned lazily on first use and the MCP
 * `initialize` handshake is done once. Requests may be issued
 * concurrently; responses are matched by JSON-RPC id.
 */

import { spawn } from "node:child_process";
import type { ChildProcessWithoutNullStreams } from "node:child_process";

import type {
  ActionKind,
  AuditVerifyResult,
  DoResult,
  InitializeResult,
  PolicyDecision,
  SarixClientOptions,
  StopResult,
  ToolCallEnvelope,
  ToolDefinition,
} from "./types.ts";

export const DEFAULT_PROTOCOL_VERSION = "2024-11-05";
export const CLIENT_VERSION = "0.1.0";

/** The server answered with a JSON-RPC error object. */
export class SarixRpcError extends Error {
  readonly code: number;
  readonly data: unknown;

  constructor(code: number, message: string, data?: unknown) {
    super(message);
    this.name = "SarixRpcError";
    this.code = code;
    this.data = data;
  }
}

/**
 * A tool ran but reported failure (`isError: true`, payload `ok: false`),
 * e.g. `sarix_do` could not understand the task or the audit chain is
 * broken. The full server payload is on `.payload`.
 */
export class SarixToolError extends Error {
  readonly tool: string;
  readonly payload: Record<string, unknown>;

  constructor(tool: string, payload: Record<string, unknown>) {
    const detail =
      typeof payload.error === "string"
        ? payload.error
        : typeof payload.summary === "string"
          ? payload.summary
          : JSON.stringify(payload);
    super(`${tool} failed: ${detail}`);
    this.name = "SarixToolError";
    this.tool = tool;
    this.payload = payload;
  }
}

/** No response from the server within the request timeout. */
export class SarixTimeoutError extends Error {
  readonly method: string;
  readonly timeoutMs: number;

  constructor(method: string, timeoutMs: number) {
    super(`Sarix MCP request "${method}" timed out after ${timeoutMs}ms`);
    this.name = "SarixTimeoutError";
    this.method = method;
    this.timeoutMs = timeoutMs;
  }
}

interface PendingRequest {
  method: string;
  resolve: (value: unknown) => void;
  reject: (err: Error) => void;
  timer: ReturnType<typeof setTimeout>;
}

export class SarixClient {
  readonly #options: Required<
    Pick<SarixClientOptions, "command" | "args" | "requestTimeoutMs" | "protocolVersion" | "clientName" | "clientVersion">
  > &
    Pick<SarixClientOptions, "cwd" | "env">;

  #proc: ChildProcessWithoutNullStreams | null = null;
  #stdoutBuffer = "";
  #stderrTail = "";
  #nextId = 1;
  #pending = new Map<number, PendingRequest>();
  #connecting: Promise<InitializeResult> | null = null;
  #initializeResult: InitializeResult | null = null;
  #exited = false;
  #exitInfo = "";

  constructor(options: SarixClientOptions = {}) {
    this.#options = {
      command: options.command ?? "python3",
      args: options.args ?? ["-m", "sarix.cli", "mcp", "serve"],
      cwd: options.cwd,
      env: options.env,
      requestTimeoutMs: options.requestTimeoutMs ?? 30_000,
      protocolVersion: options.protocolVersion ?? DEFAULT_PROTOCOL_VERSION,
      clientName: options.clientName ?? "opensarix-typescript",
      clientVersion: options.clientVersion ?? CLIENT_VERSION,
    };
  }

  /** Result of the `initialize` handshake, once connected. */
  get serverInfo(): InitializeResult["serverInfo"] | null {
    return this.#initializeResult?.serverInfo ?? null;
  }

  /** Last chunk of the server's stderr (diagnostics; capped). */
  get stderrTail(): string {
    return this.#stderrTail;
  }

  /**
   * Spawn the server (if needed) and run the MCP initialize handshake.
   * Safe to call repeatedly; later calls return the cached result.
   * Every other method connects lazily, so calling this is optional.
   */
  connect(): Promise<InitializeResult> {
    if (this.#initializeResult) return Promise.resolve(this.#initializeResult);
    if (!this.#connecting) {
      this.#connecting = this.#doConnect().catch((err: unknown) => {
        this.#connecting = null;
        throw err;
      });
    }
    return this.#connecting;
  }

  async #doConnect(): Promise<InitializeResult> {
    this.#spawn();
    const result = (await this.#request("initialize", {
      protocolVersion: this.#options.protocolVersion,
      capabilities: {},
      clientInfo: {
        name: this.#options.clientName,
        version: this.#options.clientVersion,
      },
    })) as InitializeResult;
    this.#notify("notifications/initialized", {});
    this.#initializeResult = result;
    return result;
  }

  /** MCP `ping`. Resolves with the (empty) result object. */
  async ping(): Promise<Record<string, unknown>> {
    await this.connect();
    return (await this.#request("ping", {})) as Record<string, unknown>;
  }

  /** MCP `tools/list` — the server's tool definitions with schemas. */
  async listTools(): Promise<ToolDefinition[]> {
    await this.connect();
    const result = (await this.#request("tools/list", {})) as {
      tools: ToolDefinition[];
    };
    return result.tools;
  }

  /**
   * Call any MCP tool by name and return its structured payload.
   * Throws SarixToolError when the tool reports `isError`, unless
   * `throwOnError: false` is passed (then the payload is returned as-is).
   * Throws SarixRpcError for protocol-level errors (unknown tool, bad
   * arguments, ...).
   */
  async callTool<T extends Record<string, unknown> = Record<string, unknown>>(
    name: string,
    args: Record<string, unknown> = {},
    opts: { throwOnError?: boolean } = {},
  ): Promise<T> {
    await this.connect();
    const envelope = (await this.#request("tools/call", {
      name,
      arguments: args,
    })) as ToolCallEnvelope;
    const payload = extractPayload(envelope);
    if (envelope.isError && opts.throwOnError !== false) {
      throw new SarixToolError(name, payload);
    }
    return payload as T;
  }

  /**
   * `sarix_do` — run a task through Sarix (plan, policy-check, execute,
   * verify). With `dryRun: true` it only plans, executing nothing.
   * Throws SarixToolError (payload on `.payload`) when the task fails.
   */
  async do(task: string, opts: { dryRun?: boolean } = {}): Promise<DoResult> {
    if (typeof task !== "string" || task.trim() === "") {
      throw new TypeError("SarixClient.do requires a non-empty task string");
    }
    return this.callTool<DoResult>("sarix_do", {
      task,
      dry_run: opts.dryRun ?? false,
    });
  }

  /**
   * `sarix_policy_check` — ask the policy engine about an action kind.
   * Note: a "not allowed" answer is a normal result, not an exception.
   * `pay` (T4) always needs approval and is never auto-allowed.
   */
  async policyCheck(
    kind: ActionKind,
    opts: { params?: Record<string, unknown>; description?: string } = {},
  ): Promise<PolicyDecision> {
    if (typeof kind !== "string" || kind.trim() === "") {
      throw new TypeError("SarixClient.policyCheck requires a non-empty kind string");
    }
    return this.callTool<PolicyDecision>("sarix_policy_check", {
      kind,
      params: opts.params ?? {},
      description: opts.description ?? "",
    });
  }

  /**
   * `sarix_audit_verify` — verify the audit log hash chain.
   * Throws SarixToolError (payload has count/broken_at) if the chain
   * is broken; use callTool(..., { throwOnError: false }) to inspect
   * a broken chain without an exception.
   */
  async auditVerify(): Promise<AuditVerifyResult> {
    return this.callTool<AuditVerifyResult>("sarix_audit_verify", {});
  }

  /** `sarix_stop` — trip the file-based kill switch. */
  async stop(): Promise<StopResult> {
    return this.callTool<StopResult>("sarix_stop", {});
  }

  /**
   * Close the server: end its stdin (the server exits on EOF), wait
   * briefly, then SIGTERM/SIGKILL if it is still alive. Idempotent.
   */
  async close(): Promise<void> {
    const proc = this.#proc;
    this.#rejectAllPending(new Error("SarixClient closed"));
    if (!proc || this.#exited) return;
    const exited = new Promise<void>((resolve) => {
      proc.once("exit", () => resolve());
    });
    proc.stdin.end();
    const grace = new Promise<"timeout">((resolve) =>
      setTimeout(() => resolve("timeout"), 2_000).unref?.(),
    );
    if ((await Promise.race([exited.then(() => "exited" as const), grace])) === "timeout") {
      proc.kill("SIGTERM");
      const killGrace = new Promise<"timeout">((resolve) =>
        setTimeout(() => resolve("timeout"), 1_000).unref?.(),
      );
      if ((await Promise.race([exited.then(() => "exited" as const), killGrace])) === "timeout") {
        proc.kill("SIGKILL");
        await exited;
      }
    }
  }

  // ------------------------------------------------------------------
  // Transport internals
  // ------------------------------------------------------------------

  #spawn(): void {
    if (this.#proc) return;
    const proc = spawn(this.#options.command, this.#options.args, {
      cwd: this.#options.cwd,
      env: { ...process.env, ...this.#options.env },
      stdio: ["pipe", "pipe", "pipe"],
    });
    this.#proc = proc;

    proc.stdout.setEncoding("utf8");
    proc.stdout.on("data", (chunk: string) => this.#onStdout(chunk));

    proc.stderr.setEncoding("utf8");
    proc.stderr.on("data", (chunk: string) => {
      this.#stderrTail = (this.#stderrTail + chunk).slice(-4_000);
    });

    proc.on("error", (err) => {
      this.#exited = true;
      this.#exitInfo = `failed to start "${this.#options.command}": ${err.message}`;
      this.#rejectAllPending(new Error(this.#exitInfo));
    });
    proc.on("exit", (code, signal) => {
      this.#exited = true;
      this.#exitInfo =
        `Sarix MCP server exited (code=${code ?? "null"}, signal=${signal ?? "null"})` +
        (this.#stderrTail.trim() ? `\nstderr tail:\n${this.#stderrTail.trim()}` : "");
      this.#rejectAllPending(new Error(this.#exitInfo));
    });
    // Writing to a dead process's stdin raises EPIPE asynchronously;
    // the exit handler above already reports the real failure.
    proc.stdin.on("error", () => {});
  }

  #onStdout(chunk: string): void {
    this.#stdoutBuffer += chunk;
    let newline = this.#stdoutBuffer.indexOf("\n");
    while (newline !== -1) {
      const line = this.#stdoutBuffer.slice(0, newline).trim();
      this.#stdoutBuffer = this.#stdoutBuffer.slice(newline + 1);
      if (line) this.#onMessage(line);
      newline = this.#stdoutBuffer.indexOf("\n");
    }
  }

  #onMessage(line: string): void {
    let message: {
      id?: number | string | null;
      result?: unknown;
      error?: { code: number; message: string; data?: unknown };
    };
    try {
      message = JSON.parse(line) as typeof message;
    } catch {
      return; // Not JSON-RPC; ignore rather than crash the client.
    }
    if (typeof message.id !== "number") return; // notification from server
    const pending = this.#pending.get(message.id);
    if (!pending) return;
    this.#pending.delete(message.id);
    clearTimeout(pending.timer);
    if (message.error) {
      pending.reject(
        new SarixRpcError(message.error.code, message.error.message, message.error.data),
      );
    } else {
      pending.resolve(message.result);
    }
  }

  #request(method: string, params: Record<string, unknown>): Promise<unknown> {
    if (this.#exited) return Promise.reject(new Error(this.#exitInfo));
    const proc = this.#proc;
    if (!proc) return Promise.reject(new Error("SarixClient is not connected"));
    const id = this.#nextId++;
    const timeoutMs = this.#options.requestTimeoutMs;
    return new Promise<unknown>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.#pending.delete(id);
        reject(new SarixTimeoutError(method, timeoutMs));
      }, timeoutMs);
      this.#pending.set(id, { method, resolve, reject, timer });
      proc.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
    });
  }

  #notify(method: string, params: Record<string, unknown>): void {
    this.#proc?.stdin.write(JSON.stringify({ jsonrpc: "2.0", method, params }) + "\n");
  }

  #rejectAllPending(err: Error): void {
    for (const pending of this.#pending.values()) {
      clearTimeout(pending.timer);
      pending.reject(err);
    }
    this.#pending.clear();
  }
}

/**
 * Prefer `structuredContent`; fall back to parsing the first text
 * content block as JSON (older/other MCP servers may only send text).
 */
function extractPayload(envelope: ToolCallEnvelope): Record<string, unknown> {
  if (envelope.structuredContent && typeof envelope.structuredContent === "object") {
    return envelope.structuredContent;
  }
  const text = envelope.content?.find((block) => block.type === "text")?.text;
  if (typeof text === "string") {
    try {
      const parsed: unknown = JSON.parse(text);
      if (parsed && typeof parsed === "object") {
        return parsed as Record<string, unknown>;
      }
    } catch {
      // fall through to the raw-text payload below
    }
    return { ok: !envelope.isError, text };
  }
  return { ok: !envelope.isError };
}
