/**
 * Tests run against the REAL Sarix MCP server
 * (`python3 -m sarix.cli mcp serve`) spawned from the repo root,
 * with a throwaway sandbox dir. No mocks for the protocol itself;
 * the only fake is a silent process for the timeout path.
 *
 * Run: npm test   (node --test test/)
 */

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

import {
  SarixClient,
  SarixRpcError,
  SarixTimeoutError,
  SarixToolError,
} from "../src/index.ts";

const packageDir = dirname(dirname(fileURLToPath(import.meta.url)));
const repoRoot = dirname(dirname(packageDir)); // packages/typescript -> repo root
const cliPath = join(packageDir, "src", "cli.ts");

let sandbox: string;
let client: SarixClient;

before(() => {
  sandbox = mkdtempSync(join(tmpdir(), "sarix-ts-test-"));
  client = new SarixClient({ cwd: repoRoot, env: { SARIX_SANDBOX: sandbox } });
});

after(async () => {
  await client.close();
  rmSync(sandbox, { recursive: true, force: true });
});

test("connect: initialize handshake returns Sarix serverInfo", async () => {
  const result = await client.connect();
  assert.equal(result.serverInfo.name, "Sarix");
  assert.equal(typeof result.serverInfo.version, "string");
  assert.equal(result.protocolVersion, "2024-11-05");
  // Second call returns the cached handshake, no respawn.
  assert.equal(await client.connect(), result);
});

test("ping resolves", async () => {
  assert.deepEqual(await client.ping(), {});
});

test("listTools returns exactly the 4 Sarix tools with schemas", async () => {
  const tools = await client.listTools();
  assert.deepEqual(
    tools.map((t) => t.name).sort(),
    ["sarix_audit_verify", "sarix_do", "sarix_policy_check", "sarix_stop"],
  );
  const doTool = tools.find((t) => t.name === "sarix_do");
  assert.deepEqual(doTool?.inputSchema.required, ["task"]);
});

test("policyCheck: file_read is T0 auto-allowed", async () => {
  const decision = await client.policyCheck("file_read");
  assert.equal(decision.ok, true);
  assert.equal(decision.allowed, true);
  assert.equal(decision.tier, "T0");
  assert.equal(decision.needs_approval, false);
});

test("policyCheck: pay is T4, never auto-allowed, needs approval", async () => {
  const decision = await client.policyCheck("pay", {
    params: { amount: 500 },
    description: "test payment",
  });
  assert.equal(decision.allowed, false);
  assert.equal(decision.tier, "T4");
  assert.equal(decision.needs_approval, true);
});

test("policyCheck: unknown kind fails closed", async () => {
  const decision = await client.policyCheck("launch_missiles");
  assert.equal(decision.allowed, false);
  assert.equal(decision.needs_approval, true);
});

test("concurrent requests are matched to the right responses", async () => {
  const kinds = ["file_read", "pay", "file_delete", "noop", "mail_send"];
  const decisions = await Promise.all(kinds.map((k) => client.policyCheck(k)));
  assert.deepEqual(
    decisions.map((d) => d.kind),
    kinds,
  );
});

test("do: dry-run plans without executing", async () => {
  const result = await client.do("report file dhundho", { dryRun: true });
  assert.equal(result.ok, true);
  assert.equal(result.task, "report file dhundho");
  assert.ok(Array.isArray(result.plan) && result.plan.length >= 1);
  assert.deepEqual(result.steps, []);
  assert.equal(typeof result.summary, "string");
});

test("do: unintelligible task throws SarixToolError with payload", async () => {
  await assert.rejects(
    client.do("zxqv blorp fnord", { dryRun: true }),
    (err: unknown) => {
      assert.ok(err instanceof SarixToolError);
      assert.equal(err.tool, "sarix_do");
      assert.equal(err.payload.ok, false);
      return true;
    },
  );
});

test("auditVerify: chain shape (ok/count/broken_at)", async () => {
  const result = await client.auditVerify();
  assert.equal(result.ok, true);
  assert.equal(typeof result.count, "number");
  assert.ok(result.count >= 0);
  assert.equal(result.broken_at, null);
});

test("unknown tool is a JSON-RPC error (-32602)", async () => {
  await assert.rejects(client.callTool("sarix_nope", {}), (err: unknown) => {
    assert.ok(err instanceof SarixRpcError);
    assert.equal(err.code, -32602);
    return true;
  });
});

test("client-side validation rejects empty task/kind", async () => {
  await assert.rejects(client.do("   "), TypeError);
  await assert.rejects(client.policyCheck(""), TypeError);
});

test("timeout: silent server rejects with SarixTimeoutError", async () => {
  const silent = new SarixClient({
    command: process.execPath,
    args: ["-e", "setInterval(() => {}, 1000)"],
    requestTimeoutMs: 300,
  });
  try {
    await assert.rejects(silent.connect(), SarixTimeoutError);
  } finally {
    await silent.close();
  }
});

test("stop: trips the kill switch file in the sandbox", async () => {
  const result = await client.stop();
  assert.equal(result.ok, true);
  assert.equal(result.stopped, true);
  assert.equal(result.tripped, true);
  assert.ok(existsSync(join(sandbox, ".sarix-killswitch")));
});

// ---------------------------------------------------------------------
// CLI wrapper (spawned as `node src/cli.ts ...`, like the bin entry)
// ---------------------------------------------------------------------

function runCli(args: string[], cliSandbox: string) {
  return spawnSync(
    process.execPath,
    [cliPath, ...args, "--cwd", repoRoot, "--sandbox", cliSandbox],
    { encoding: "utf8", timeout: 60_000 },
  );
}

test("cli: policy pay --json exits 3 with needs_approval payload", () => {
  const dir = mkdtempSync(join(tmpdir(), "sarix-ts-cli-"));
  try {
    const run = runCli(["policy", "pay", "--json"], dir);
    assert.equal(run.status, 3, run.stderr);
    const payload = JSON.parse(run.stdout) as Record<string, unknown>;
    assert.equal(payload.allowed, false);
    assert.equal(payload.needs_approval, true);
    assert.equal(payload.tier, "T4");
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("cli: tools lists the 4 tools; audit exits 0", () => {
  const dir = mkdtempSync(join(tmpdir(), "sarix-ts-cli-"));
  try {
    const tools = runCli(["tools", "--json"], dir);
    assert.equal(tools.status, 0, tools.stderr);
    const parsed = JSON.parse(tools.stdout) as { tools: Array<{ name: string }> };
    assert.equal(parsed.tools.length, 4);

    const audit = runCli(["audit"], dir);
    assert.equal(audit.status, 0, audit.stderr);
    assert.match(audit.stdout, /audit chain OK/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("cli: --help exits 0, unknown command exits 2", () => {
  const help = spawnSync(process.execPath, [cliPath, "--help"], { encoding: "utf8" });
  assert.equal(help.status, 0);
  assert.match(help.stdout, /sarix-ts/);

  const bad = spawnSync(process.execPath, [cliPath, "frobnicate"], { encoding: "utf8" });
  assert.equal(bad.status, 2);
});
