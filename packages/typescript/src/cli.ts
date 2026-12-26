#!/usr/bin/env node
/**
 * sarix-ts — CLI wrapper around the Sarix MCP server, via SarixClient.
 *
 *   sarix-ts do "report file dhundho" [--dry-run]
 *   sarix-ts policy pay [--params '{"amount":500}'] [--description "..."]
 *   sarix-ts audit
 *   sarix-ts stop
 *   sarix-ts tools
 *   sarix-ts ping
 *
 * Global flags (anywhere): --json, --sandbox <dir>, --cwd <dir>,
 * --python <bin>, --timeout <ms>, --help, --version.
 *
 * Exit codes: 0 ok · 1 tool/server failure (incl. broken audit chain,
 * failed task) · 2 usage error · 3 policy check answered "not allowed".
 */

import { SarixClient, SarixToolError, CLIENT_VERSION } from "./client.ts";
import type { SarixClientOptions } from "./types.ts";

const USAGE = `sarix-ts ${CLIENT_VERSION} — Sarix (OpenSarix) MCP client CLI

Usage:
  sarix-ts do "<task>" [--dry-run]     Run a task through Sarix
  sarix-ts policy <kind> [options]     Policy-check an action kind
                                       (file_read, file_write, pay, ...)
  sarix-ts audit                       Verify the audit log hash chain
  sarix-ts stop                        Trip the kill switch
  sarix-ts tools                       List the server's MCP tools
  sarix-ts ping                        Ping the MCP server

Options:
  --json                Print the raw JSON payload only
  --dry-run             (do) Plan only, execute nothing
  --params <json>       (policy) Action params as a JSON object
  --description <text>  (policy) Human description of the action
  --sandbox <dir>       Sarix sandbox dir (SARIX_SANDBOX)
  --cwd <dir>           Working dir for the server (default: current dir;
                        the sarix Python package must be importable there)
  --python <bin>        Python binary for the server (default: python3)
  --timeout <ms>        Per-request timeout (default: 30000)
  --help                Show this help
  --version             Show version

Exit codes: 0 ok, 1 tool/server failure, 2 usage error,
            3 policy answered "not allowed"`;

interface ParsedArgs {
  positionals: string[];
  json: boolean;
  dryRun: boolean;
  params?: string;
  description?: string;
  sandbox?: string;
  cwd?: string;
  python?: string;
  timeoutMs?: number;
  help: boolean;
  version: boolean;
}

class UsageError extends Error {}

function parseArgs(argv: string[]): ParsedArgs {
  const parsed: ParsedArgs = {
    positionals: [],
    json: false,
    dryRun: false,
    help: false,
    version: false,
  };
  const valueFlags = new Map<string, (value: string) => void>([
    ["--params", (v) => (parsed.params = v)],
    ["--description", (v) => (parsed.description = v)],
    ["--sandbox", (v) => (parsed.sandbox = v)],
    ["--cwd", (v) => (parsed.cwd = v)],
    ["--python", (v) => (parsed.python = v)],
    [
      "--timeout",
      (v) => {
        const ms = Number(v);
        if (!Number.isFinite(ms) || ms <= 0) {
          throw new UsageError(`--timeout must be a positive number, got: ${v}`);
        }
        parsed.timeoutMs = ms;
      },
    ],
  ]);

  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i] as string;
    if (arg === "--json") parsed.json = true;
    else if (arg === "--dry-run") parsed.dryRun = true;
    else if (arg === "--help" || arg === "-h") parsed.help = true;
    else if (arg === "--version" || arg === "-v") parsed.version = true;
    else if (valueFlags.has(arg)) {
      const value = argv[++i];
      if (value === undefined) throw new UsageError(`${arg} requires a value`);
      valueFlags.get(arg)?.(value);
    } else if (arg.startsWith("--")) {
      throw new UsageError(`unknown flag: ${arg}`);
    } else {
      parsed.positionals.push(arg);
    }
  }
  return parsed;
}

function printPayload(payload: unknown): void {
  console.log(JSON.stringify(payload, null, 2));
}

async function main(argv: string[]): Promise<number> {
  let args: ParsedArgs;
  try {
    args = parseArgs(argv);
  } catch (err) {
    console.error(`sarix-ts: ${err instanceof Error ? err.message : String(err)}\n\n${USAGE}`);
    return 2;
  }

  if (args.help) {
    console.log(USAGE);
    return 0;
  }
  if (args.version) {
    console.log(CLIENT_VERSION);
    return 0;
  }

  const [command, ...rest] = args.positionals;
  const known = ["do", "policy", "audit", "stop", "tools", "ping"];
  if (!command || !known.includes(command)) {
    console.error(
      `sarix-ts: ${command ? `unknown command: ${command}` : "no command given"}\n\n${USAGE}`,
    );
    return 2;
  }
  if ((command === "do" || command === "policy") && rest.length === 0) {
    console.error(
      `sarix-ts: "${command}" requires ${command === "do" ? "a task" : "an action kind"}\n\n${USAGE}`,
    );
    return 2;
  }

  const options: SarixClientOptions = {
    command: args.python ?? "python3",
    cwd: args.cwd,
    requestTimeoutMs: args.timeoutMs,
    env: args.sandbox ? { SARIX_SANDBOX: args.sandbox } : undefined,
  };
  const client = new SarixClient(options);

  try {
    switch (command) {
      case "ping": {
        await client.ping();
        if (args.json) printPayload({ ok: true, server: client.serverInfo });
        else console.log(`pong — ${client.serverInfo?.name ?? "Sarix"} ${client.serverInfo?.version ?? ""}`.trim());
        return 0;
      }
      case "tools": {
        const tools = await client.listTools();
        if (args.json) printPayload({ tools });
        else for (const tool of tools) console.log(`${tool.name}\n  ${tool.description}`);
        return 0;
      }
      case "do": {
        const result = await client.do(rest.join(" "), { dryRun: args.dryRun });
        if (args.json) printPayload(result);
        else console.log(result.summary);
        return result.ok ? 0 : 1;
      }
      case "policy": {
        let params: Record<string, unknown> | undefined;
        if (args.params !== undefined) {
          try {
            const parsed: unknown = JSON.parse(args.params);
            if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
              throw new Error("not a JSON object");
            }
            params = parsed as Record<string, unknown>;
          } catch {
            console.error(`sarix-ts: --params must be a JSON object, got: ${args.params}`);
            return 2;
          }
        }
        const decision = await client.policyCheck(rest[0] as string, {
          params,
          description: args.description,
        });
        if (args.json) printPayload(decision);
        else {
          console.log(
            `${decision.kind}: tier=${decision.tier} ` +
              `allowed=${decision.allowed} needs_approval=${decision.needs_approval}\n` +
              `  ${decision.reason}`,
          );
        }
        return decision.allowed ? 0 : 3;
      }
      case "audit": {
        const result = await client.auditVerify();
        if (args.json) printPayload(result);
        else {
          console.log(
            result.ok
              ? `audit chain OK — ${result.count} entries verified`
              : `audit chain BROKEN at index ${result.broken_at} (${result.count} entries)`,
          );
        }
        return result.ok ? 0 : 1;
      }
      case "stop": {
        const result = await client.stop();
        if (args.json) printPayload(result);
        else console.log("kill switch tripped — Sarix work will stop");
        return 0;
      }
      default:
        return 2; // unreachable: command checked against `known` above
    }
  } catch (err) {
    if (err instanceof SarixToolError) {
      // The tool answered with a failure payload (failed task, broken
      // audit chain, ...). Show the payload, not just the message.
      if (args.json) printPayload(err.payload);
      else console.error(`sarix-ts: ${err.message}`);
      return 1;
    }
    console.error(`sarix-ts: ${err instanceof Error ? err.message : String(err)}`);
    return 1;
  } finally {
    await client.close();
  }
}

process.exitCode = await main(process.argv.slice(2));
