# Sarix Architecture

**OpenSarix — Rule Every Screen.**

Sarix is built as seven layers. The split is deliberate: the layer that
*proposes* an action is never the layer that *permits* it, and the layer
that *executes* it can only touch what the policy allowed, inside a
sandbox, under an audit log.

The core is 37 Python modules (about 22,900 lines), standard library
only, Python 3.12+. No framework, no daemon required: the CLI, the MCP
server, and the overlay UI are all entry points into the same engine.

## The seven layers

| # | Layer | Job | Main modules |
|---|---|---|---|
| 1 | **Senses** | See the screen and hear the user: OCR, vision interface, voice in/out | `vision.py`, `ocr.py`, `ocr_live.py`, `voice.py`, `voice_live.py` |
| 2 | **Brain** | Understand and plan: intent parsing (Hindi/Hinglish/English), planner–executor–verifier loop, model routing | `intent.py`, `core.py`, `router.py`, `model_live.py`, `meters.py` |
| 3 | **Hands** | Act on the machine: sandboxed files, browser extraction and CDP control, platform adapters, mail, skills | `linux_op.py`, `browser_op.py`, `cdp.py`, `cdp_deep.py`, `platform_ops.py`, `mail_*.py`, `skills_impl.py`, `skills_deep.py` |
| 4 | **Memory** | Remember locally: SQLite store, task history, routines, encrypted key-value store | `memory.py`, `crypto_store.py`, `crypto_box.py` |
| 5 | **Shield** | Decide what is allowed: T0–T5 policy engine, hash-chained audit, kill switch | `policy.py`, `audit.py`, `killswitch.py` |
| 6 | **Mesh** | Connect outward: MCP server for other agents, phone companion, overlay UI, desktop shell | `mcp_server.py`, `companion.py`, `ui_server.py`, `desktop/` |
| 7 | **Evolution** | Measure and improve: benchmark suites, agent compare, skill marketplace, machine test kit | `bench.py`, `bench2.py`, `bench_osworld.py`, `bench_compare.py`, `marketplace.py`, `machine_kit.py` |

## How a task flows

```mermaid
flowchart TD
    U["You: 'report file dhundho'"] --> S["1 Senses<br/>voice / text in"]
    S --> B["2 Brain<br/>intent + plan<br/>(core.py, intent.py, router.py)"]
    B --> P{"5 Shield<br/>policy.py<br/>tier T0-T5?"}
    P -->|"T0 / T1 auto"| H["3 Hands<br/>sandboxed execution<br/>(linux_op, browser_op, skills)"]
    P -->|"T2 / T3 / T4"| A["Your approval<br/>exact action shown"]
    A -->|"approved"| H
    A -->|"rejected"| STOP["Nothing happens"]
    P -->|"T5 blocked"| STOP
    H --> V["Verifier<br/>did it actually work?"]
    V --> M["4 Memory<br/>SQLite history + routines"]
    H --> L["5 Shield<br/>audit.py hash-chained log"]
    K["Kill switch<br/>'ruk' / companion"] -.->|"checked before<br/>every step"| H
    X["6 Mesh<br/>MCP / companion / UI"] -.-> B
    E["7 Evolution<br/>171-task benchmark"] -.->|"measures"| B
    E -.->|"measures"| H
    E -.->|"measures"| P
```

Step by step:

1. **Intent.** `intent.py` parses Hindi, Hinglish, and English with
   deterministic rules ("report file dhundho", "naam badlo X se Y",
   "ruk / stop / band karo"). A configured model can assist via
   `router.py`; with no key, the offline rule engine still works.
2. **Plan.** `core.py` builds a step plan. Several candidate plans can
   be scored and pruned — this is what "quantum-inspired" means here:
   parallel plan exploration and scoring in ordinary code. Sarix does
   not run on a quantum computer and never claims to.
3. **Policy gate.** Every step goes through `policy.py` before it runs.
   T0 (read) and T1 (reversible write) run automatically and are
   audited. T2 (send), T3 (delete), and T4 (pay) need your explicit
   approval. T5 (read secrets, delete logs, bypass policy) is blocked
   with no approval path. The model proposes; the policy engine — plain
   deterministic code — decides. See [Safety](SAFETY.md).
4. **Execution.** Hands act inside the sandbox jail (`linux_op.py`),
   read-only on the web (`browser_op.py`), or through the Chrome
   DevTools Protocol (`cdp.py`, `cdp_deep.py`) where a browser session
   is available. Platform adapters (`platform_ops.py`) present one
   operator interface over Linux, Windows, and macOS; adapters that
   have not run on real hardware are labelled untested until the
   [machine test kit](MACHINE-TEST-KIT.md) verifies them.
5. **Verification.** The verifier checks the result instead of trusting
   the executor's word. A step that did not achieve its goal is
   reported as failed, with the real error.
6. **Audit + memory.** Every event is appended to a SHA-256
   hash-chained log (`audit.py`); tampering breaks the chain and
   `verify()` locates the break. Task history and routines live in
   local SQLite (`memory.py`). Nothing leaves the machine by default.

The **kill switch** (`killswitch.py`) is a file, checked before every
step, so another process — or the phone companion — can stop Sarix
mid-task.

## Entry points

| Entry point | Command | Notes |
|---|---|---|
| CLI | `python3 -m sarix.cli do "<task>"` | `--dry-run` previews plan + policy decisions; `--yes` approves for that run only |
| MCP server | `python3 -m sarix.cli mcp serve` | stdio JSON-RPC 2.0; tools `sarix_do`, `sarix_policy_check`, `sarix_audit_verify`, `sarix_stop` |
| Overlay UI | `sarix/ui_server.py` + `ui/` | standalone page, zero external CDN, visible kill-switch button |
| Phone companion | `sarix/companion.py` | local web remote for approval cards and kill switch; see [Android Companion](ANDROID-COMPANION.md) |
| Desktop shell | `desktop/` (Tauri 2) | scaffold; build guide and honest status in [Tauri Build](TAURI-BUILD.md) |

## Design rules

- **Stdlib only.** Zero dependencies is a security and longevity
  choice: nothing to break, nothing to audit upstream, runs anywhere
  Python 3.12 runs.
- **Local-first.** Memory, logs, and keys stay on your machine.
  Telemetry is off by default; screenshots and voice are never
  telemetry.
- **The Shield is never paywalled.** Policy, audit, and the kill switch
  are open core, permanently. Any future paid layer is cloud/team/
  enterprise convenience — never safety.
- **Honest labels.** Untested adapters say "untested". Missing tools
  (tesseract, a model key, a browser) produce a plain message, never
  invented output.
- **Measured, not marketed.** The Evolution layer exists so claims can
  be checked: 171 offline benchmark tasks and a 772-test suite, both
  runnable with one command. See [Benchmark](BENCHMARK.md).
