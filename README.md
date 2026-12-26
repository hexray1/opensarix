# OpenSarix

**Rule Every Screen.** 👑

Sarix is an open-source **Sovereign Screen Operator**: you say the task, Sarix plans it,
checks it against a hard safety policy, does it inside a sandbox, verifies the result,
and writes a tamper-evident audit log of everything it did.

> Tum bolo, operator kaam kare. Screen tumhari, raj tumhara.
> (You speak, the operator works. Your screen, your rule.)

No subscription tax. No black box. No "trust me bro" agent that deletes your files
and says sorry in a cute font. Sarix is built for the generation that grew up
watching AI hype — and wants receipts instead. 📸

---

## Status: Wave 1 (alpha, honest edition)

Wave 1 is a **working core**, not a finished product. Here is exactly where we are —
no inflated claims, ever.

### ✅ What actually works in Wave 1

- **CLI operator loop** — `do "<task>"` with planner → executor → verifier, dry-run
  preview, and a kill switch checked before every step.
- **Hinglish / Hindi / English intent parsing** — "report file dhundho",
  "naam badlo X se Y", "mail draft karo … ko", "website se data nikalo <url>",
  "ruk / stop / band karo", plus English equivalents.
- **Linux file operator, sandboxed** — find, rename, read, write, list inside a
  sandbox directory only. Paths outside the sandbox are rejected. Delete means
  *move to a trash folder*, never a real delete.
- **Browser extraction (read-only)** — fetch a page and extract title, text, links
  and forms. Local `file://` and `data:` pages work offline too.
- **Policy engine (the Shield)** — approval tiers T0–T5 (see below). The model
  proposes; a separate deterministic policy engine decides. The model can never
  approve its own actions.
- **Hash-chained audit log** — every event is SHA-256 chained; tampering breaks
  the chain and `verify()` tells you where.
- **Kill switch** — file-based, so another process can stop Sarix too.
- **Model router, BYOK** — NVIDIA, Gemini, OpenAI, OpenRouter, or local Ollama via
  environment keys. No key? Sarix still runs with a deterministic offline rule
  engine. Keys are never printed or logged.
- **Local memory** — SQLite-backed remember/recall, task history, routine
  suggestions. Local-first; nothing leaves your machine by default.
- **MCP server** — stdio JSON-RPC 2.0, so other agents can give Sarix hands:
  `sarix_do`, `sarix_policy_check`, `sarix_audit_verify`, `sarix_stop`.
- **Vision interface** — OCR via tesseract when available; when it isn't, Sarix
  says so plainly instead of inventing text.
- **Benchmark harness** — 30+ real tasks (files, intent, policy, local browser,
  memory, offline router). Failures are reported, never hidden.
- **Overlay UI** — standalone black + acid-lime page with task input, replay
  timeline, timer and a visible kill-switch button. Zero external CDN.

### 🚧 What does NOT work yet (Wave 2 and beyond)

Being real with you — these are **not** in Wave 1:

- ❌ **Windows** operator (UI Automation) — Wave 2
- ❌ **macOS** operator (Accessibility / ScreenCaptureKit) — Wave 2
- ❌ **Android** companion / phone operator — Wave 2
- ❌ **Voice** control (Hindi/Hinglish/English realtime) — Wave 2
- ❌ Full desktop clicking / mouse control — the CDP browser-control client is a
  labelled stub in Wave 1; extraction is read-only
- ❌ Screenshot capture — labelled stub; OCR works on image files you provide
- ❌ Cloud sync, team/enterprise layer, skill marketplace — later, and the safety
  layer will **never** be paywalled

If it's not listed under "works", assume it doesn't — yet. We would rather ship a
small thing that is true than a big thing that is marketing.

---

## Install & run

Requirements: **Python 3.12+**. Wave 1 is **stdlib only** — zero dependencies,
zero `pip install`, zero supply-chain roulette.

```bash
git clone <this-repo-url> sarix
cd sarix
python3 -m sarix.cli --help
```

That's it. If Python 3.12 runs, Sarix runs.

Optional model keys (bring your own; everything works offline without them):

```bash
export NVIDIA_API_KEY="..."      # or GEMINI_API_KEY / OPENAI_API_KEY
export OPENROUTER_API_KEY="..."  # or OLLAMA_HOST for a local model
```

Never commit keys. Sarix reads them from the environment and never logs them.

## CLI examples

```bash
# Preview a task without touching anything (plan + policy decisions only)
python3 -m sarix.cli do "report file dhundho" --dry-run

# Run a task inside the sandbox
python3 -m sarix.cli do "report file dhundho"

# Rename a file (reversible, Tier 1 — auto with audit)
python3 -m sarix.cli do "naam badlo old.txt se new.txt"

# Extract data from a web page (read-only, Tier 0)
python3 -m sarix.cli do "website se data nikalo https://example.com"

# Draft a mail (draft only — sending always needs your approval, Tier 2)
python3 -m sarix.cli do "mail draft karo team@example.com ko"

# Stop everything, right now
python3 -m sarix.cli do "ruk"

# List bundled skills
python3 -m sarix.cli skill list

# Run the benchmark (real tasks, honest numbers)
python3 -m sarix.cli bench run

# Serve Sarix as an MCP server for other agents (stdio)
python3 -m sarix.cli mcp serve
```

Run the test suite:

```bash
python3 -m unittest discover -s tests -v
```

---

## The safety promise 🛡️

This is the whole point of Sarix. Agents are powerful; power without permission
is just risk with good branding.

| Tier | What | Rule |
|------|------|------|
| **T0** | Read / look / extract | Auto — always audited |
| **T1** | Reversible write (rename, draft, sandbox write) | Auto — always audited, undoable |
| **T2** | Send (mail, message, post) | **Your approval, every time** |
| **T3** | Delete | **Your approval** + file list shown + goes to trash, not oblivion |
| **T4** | Pay / spend money | **Never auto.** Explicit approval only, no exceptions |
| **T5** | Read secrets, delete logs, bypass policy | **Blocked. Always.** |

Plus:

- **Sandbox first** — file actions are confined to the sandbox directory; escape
  attempts are rejected.
- **Audit everything** — hash-chained log Sarix itself cannot quietly edit.
- **Kill switch** — one file, one command ("ruk"), checked before every step.
- **Dry-run** — see the exact plan and policy decisions before anything happens.
- **Local-first** — memory and logs stay on your machine. Telemetry is off by
  default; screenshots/voice are never telemetry.
- **No fake undo** — if something can't be undone, Sarix says so before doing it.

We will never claim "100% prompt-injection-proof" — nobody honest can. What we
promise is defence in depth: goal lock, policy tiers, approval gates, audit, and
a kill switch. A prompt injection that reaches a T2+ action is treated as a
security bug (see [SECURITY.md](SECURITY.md)).

---

## Benchmark

We publish numbers, including the embarrassing ones. Wave 1 ships a local
benchmark of 171 real offline tasks; run it yourself with `python3 -m sarix.bench_osworld`.

<!-- BENCH-RESULTS: leader fills this in from the verified Wave 1 run. Do not invent numbers. -->

| Metric | Wave 3 result (26 Dec 2026) |
|--------|---------------|
| Tasks total | 171 |
| Tasks passed | 171 |
| Tasks failed | 0 |
| Wall time | ~0.57s |
| Test suite | 771 pass, 1 skip (voice live round-trip is env-gated; Hindi TTS+STT verified live) |
| Date / machine | 26 Dec 2026, Linux VM, Python 3.12, offline tasks |

Until that table is filled from a real run, treat every performance claim about
Sarix — including ours — as unproven. That is the deal.

---

## "Quantum-inspired", said honestly ⚛️

Sarix uses **quantum-inspired** engineering. It does **not** run on a quantum
computer, and we will never say "quantum-powered" until a real QPU is in the
production loop.

What the words actually mean in code:

- **Superposition** → parallel plan exploration: generate several plans, score
  them, pick the safest fast one.
- **Collapse** → the approval gate: many possible actions collapse into one
  permitted action through the policy engine.
- **Interference** → plan scoring/pruning: bad plans cancel out before execution.
- **Tunneling** → API-first shortcuts: if there's an API/MCP path, Sarix takes it
  instead of clicking through ten screens.
- **Entanglement** → device mesh with CRDT sync (roadmap, Wave 2+).

Same honesty rule for intelligence claims: Sarix is an operator with an
ASI-ready architecture (senses, brain, hands, memory, shield, mesh, evolution).
It is **not ASI**, and we won't use that word as a claim until benchmarks — not
vibes — say otherwise.

---

## Skills

Bundled skill playbooks live in [`skills/`](skills/):

- [`files`](skills/files/SKILL.md) — find, rename, read, organise sandbox files
- [`web-extract`](skills/web-extract/SKILL.md) — pull structured data from pages
- [`mail-draft`](skills/mail-draft/SKILL.md) — draft mail (sending needs approval)
- [`csv-excel`](skills/csv-excel/SKILL.md) — inspect and clean CSV/spreadsheet data
- [`tally-gst-note`](skills/tally-gst-note/SKILL.md) — Tally + GST working notes for Indian offices

## Contributing

PRs welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). We use DCO sign-off, not a
CLA, on purpose: the license will never be changed under you.

Security issue? Read [SECURITY.md](SECURITY.md) first — please don't open a
public issue for a vulnerability.

## License & trademark

Code is **Apache-2.0** — see [LICENSE](LICENSE). Use it, fork it, build a business
on it. The patent grant and trademark reservation in Apache-2.0 are exactly why
we chose it.

The **name "Sarix" and the Sarix logo are not licensed** — see
[TRADEMARK.md](TRADEMARK.md). Fork freely, but ship under your own name.

---

**Sarix** — Sovereign Screen Operator. Rule Every Screen. 👑
Bolte hi ho gaya — with permission, proof, and a kill switch.
