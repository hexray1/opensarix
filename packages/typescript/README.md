# opensarix — TypeScript SDK + CLI

TypeScript client for **Sarix**, the open-source Sovereign Screen Operator
(OpenSarix). It spawns the Sarix MCP server
(`python3 -m sarix.cli mcp serve`) and talks to it over stdio using
newline-delimited JSON-RPC 2.0 — the MCP stdio transport.

**Zero npm dependencies.** Node built-ins only (`node:child_process`).
Requires **Node >= 22.18**, which runs the TypeScript source directly via
native type stripping (the source uses only erasable type syntax). No
build step, no `tsc` needed at runtime.

You also need Python 3 with the `sarix` package importable — run from the
OpenSarix repo root, install the Python package, or point `cwd` at a
checkout.

## SDK

```ts
import { SarixClient } from "opensarix";

const client = new SarixClient({
  cwd: "/path/to/opensarix",        // where `sarix` is importable
  env: { SARIX_SANDBOX: "./sandbox" },
});

// Policy check — "not allowed" is a normal answer, not an exception.
// pay (T4) always needs approval and is never auto-allowed.
const decision = await client.policyCheck("pay", { params: { amount: 500 } });
console.log(decision.tier, decision.allowed, decision.needs_approval);
// "T4" false true

// Run a task (dryRun plans only, executes nothing)
const result = await client.do("report file dhundho", { dryRun: true });
console.log(result.summary);

// Verify the tamper-evident audit log hash chain
const audit = await client.auditVerify();
console.log(audit.ok, audit.count, audit.broken_at);

// Trip the kill switch
await client.stop();

await client.close();
```

The server process starts lazily on first use; the MCP `initialize`
handshake runs once. Requests may be issued concurrently — responses are
matched by JSON-RPC id.

### API

| Method | MCP tool | Returns |
| --- | --- | --- |
| `connect()` | `initialize` | `InitializeResult` (cached; optional, others connect lazily) |
| `ping()` | `ping` | `{}` |
| `listTools()` | `tools/list` | `ToolDefinition[]` (the 4 Sarix tools) |
| `do(task, { dryRun })` | `sarix_do` | `DoResult` |
| `policyCheck(kind, { params, description })` | `sarix_policy_check` | `PolicyDecision` |
| `auditVerify()` | `sarix_audit_verify` | `AuditVerifyResult` |
| `stop()` | `sarix_stop` | `StopResult` |
| `callTool(name, args, { throwOnError })` | `tools/call` | raw structured payload |
| `close()` | — | ends stdin, waits, then SIGTERM/SIGKILL if needed |

### Errors

- `SarixToolError` — the tool ran but reported failure (`ok: false`),
  e.g. a task Sarix could not understand or a broken audit chain.
  The full server payload is on `err.payload`. Pass
  `callTool(name, args, { throwOnError: false })` to inspect failure
  payloads without an exception.
- `SarixRpcError` — JSON-RPC protocol error (unknown tool, bad
  arguments); `err.code` carries the JSON-RPC error code.
- `SarixTimeoutError` — no response within `requestTimeoutMs`
  (default 30s).
- Server crash / spawn failure — pending requests reject with the exit
  code and the tail of the server's stderr.

### Options

```ts
new SarixClient({
  command: "python3",                          // server command
  args: ["-m", "sarix.cli", "mcp", "serve"],   // server arguments
  cwd: process.cwd(),                          // server working directory
  env: { SARIX_SANDBOX: "..." },               // extra env (SARIX_AUDIT_LOG,
                                               // SARIX_KILLSWITCH also honored)
  requestTimeoutMs: 30_000,
});
```

## CLI — `sarix-ts`

```sh
sarix-ts do "report file dhundho" --dry-run
sarix-ts policy pay --params '{"amount":500}'
sarix-ts audit
sarix-ts stop
sarix-ts tools
sarix-ts ping
```

Global flags: `--json` (raw payload only), `--sandbox <dir>`,
`--cwd <dir>`, `--python <bin>`, `--timeout <ms>`, `--help`, `--version`.

Exit codes: `0` ok · `1` tool/server failure (failed task, broken audit
chain) · `2` usage error · `3` policy check answered "not allowed"
(so scripts can gate on it).

From a checkout, without installing:

```sh
node packages/typescript/src/cli.ts policy pay --cwd .
```

## Tests

```sh
cd packages/typescript
npm test        # node --test "test/*.test.ts"
```

Tests spawn the **real** Python MCP server from the repo root with a
throwaway sandbox — no protocol mocks. (The one fake is a silent process
used to prove the timeout path.)

## Type checking

`tsc` and `@types/node` are not bundled (zero dependencies). The
included `tsconfig.json` is ready for editors and for
`tsc --noEmit` if you install `typescript` + `@types/node` yourself.
Runtime needs neither: Node strips the types.

## License

Apache-2.0. Sarix is the product; OpenSarix is the open-source brand.
