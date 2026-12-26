# OpenSarix v0.1.0 — First Public Release

**Sarix — the Sovereign Screen Operator. Rule Every Screen.**

You say the task (English, Hindi, or Hinglish). Sarix plans it, checks every
step against a hard safety policy, executes inside a sandbox, verifies the
result, and writes a hash-chained audit log of everything it did.

> Tum bolo, operator kaam kare. Screen tumhari, raj tumhara.
> (You speak, the operator works. Your screen, your rule.)

No subscription tax. No black box. No agent that deletes your files and
apologises in a cute font — Sarix is built for people who want receipts.

- **Repository:** https://github.com/hexray1/opensarix
- **Release date:** 26 December 2026
- **Version:** v0.1.0 (alpha — a working core, not a finished product)
- **License:** Apache-2.0 for the code; the Sarix / OpenSarix name and logo
  are trademark-reserved (see `TRADEMARK.md`). Fork freely under your own name.

---

## What v0.1.0 is

An open-source, local-first screen operator with safety as the architecture,
not a settings page:

- **CLI operator loop** — `do "<task>"`: planner → policy check → executor →
  verifier, with a dry-run preview and a kill switch checked before every step.
- **Hinglish / Hindi / English intent parsing** — "report file dhundho",
  "naam badlo X se Y", "mail draft karo … ko", "ruk / stop / band karo",
  plus English equivalents.
- **Sandboxed Linux file operator** — find, rename, read, write, and list
  inside a sandbox directory only. Paths outside the sandbox are rejected.
  Delete means *move to a trash folder*, never a real delete.
- **Browser extraction (read-only)** — fetch a page and extract its title,
  text, links, and forms. Local `file://` and `data:` pages work offline.
  A CDP browser-control client is included (see limitations).
- **Policy engine (the Shield)** — approval tiers T0–T5 (table below). The
  model only *proposes* actions; a separate deterministic policy engine
  decides. The model can never approve its own actions.
- **Hash-chained audit log** — every event is SHA-256 chained; tampering
  breaks the chain and verification tells you where.
- **Kill switch** — file-based, so another process can stop Sarix too.
- **Voice interface** — Hindi TTS + STT verified live; barge-in support.
  The full live voice round-trip test is environment-gated (see numbers).
- **OCR** — image preprocessing plus OCR (including Hindi) when tesseract
  is available; when it is not, Sarix says so plainly instead of inventing text.
- **Model router, bring your own key** — NVIDIA, Gemini, OpenAI, OpenRouter,
  or local Ollama via environment keys. No key? Sarix still runs on a
  deterministic offline rule engine. Keys are never printed or logged.
- **Local memory** — SQLite-backed remember/recall, task history, and routine
  suggestions. Local-first; nothing leaves your machine by default.
- **MCP server** — stdio JSON-RPC 2.0, so other agents can give Sarix hands:
  `sarix_do`, `sarix_policy_check`, `sarix_audit_verify`, `sarix_stop`.
- **Bundled skills** — including Excel, Tally, and WhatsApp-draft skills
  (drafts only; sending always needs your approval).
- **Android companion** — approval and kill-switch from your phone.
- **Overlay UI** — a standalone page with task input, replay timeline, timer,
  and a visible kill-switch button. Zero external CDN.
- **Benchmark harness** — 171 real offline tasks. Failures are reported,
  never hidden.

## The numbers (receipts, not marketing)

Verified on 26 December 2026, Linux VM, Python 3.12, offline tasks:

| Metric | Wave 1 (25 Dec 2026) | Wave 2 (26 Dec 2026) | Wave 3 / v0.1.0 (26 Dec 2026) |
|--------|----------------------|----------------------|-------------------------------|
| Test suite | 180 pass, 1 skip | 472 pass, 2 skip | **771 pass, 1 skip** (772 ran) |
| Benchmark | 52/52 | 125/125 | **171/171 pass** |
| Benchmark wall time | — | — | ~0.57 s |
| Dependencies | stdlib only | stdlib only | stdlib only, zero-dependency core |

The 1 skipped test is the live voice round-trip, which is environment-gated;
Hindi TTS + STT were verified live separately. The benchmark is local and
offline; no head-to-head comparison against other agents has been run yet,
so we make no "best in class" claim. Verify every number yourself:

```bash
python3 -m unittest discover -s tests -v
python3 -m sarix.bench_osworld
```

## Install

Requirements: **Python 3.12+**. The core is **stdlib only** — zero
dependencies, zero `pip install`, zero supply-chain roulette.

```bash
git clone https://github.com/hexray1/opensarix.git
cd opensarix
python3 -m sarix.cli --help
```

That's it. If Python 3.12 runs, Sarix runs.

> Note: `pip install sarix` is **not** this project — that PyPI name belongs
> to someone else. Clone from GitHub until an official package name ships.

Optional model keys (bring your own; everything works offline without them).
Set the provider key of your choice in the environment — for example
`NVIDIA_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, or
`OPENROUTER_API_KEY`. Never commit keys; Sarix reads them from the
environment and never logs them.

## Demo — 60 seconds

```bash
# 1. Preview a task without touching anything (plan + policy decisions only)
python3 -m sarix.cli do "report file dhundho" --dry-run

# 2. Run it inside the sandbox
python3 -m sarix.cli do "report file dhundho"

# 3. Rename a file (reversible, Tier 1 — auto with audit)
python3 -m sarix.cli do "naam badlo old.txt se new.txt"

# 4. Extract data from a web page (read-only, Tier 0)
python3 -m sarix.cli do "website se data nikalo https://example.com"

# 5. Draft a mail (draft only — sending always needs your approval, Tier 2)
python3 -m sarix.cli do "mail draft karo team@example.com ko"

# 6. Stop everything, right now
python3 -m sarix.cli do "ruk"

# 7. List bundled skills
python3 -m sarix.cli skill list

# 8. Run the benchmark (real tasks, honest numbers)
python3 -m sarix.bench_osworld

# 9. Serve Sarix as an MCP server for other agents (stdio)
python3 -m sarix.cli mcp serve
```

## The safety promise

Agents are powerful; power without permission is just risk with good branding.

| Tier | What | Rule |
|------|------|------|
| **T0** | Read / look / extract | Auto — always audited |
| **T1** | Reversible write (rename, draft, sandbox write) | Auto — always audited, undoable |
| **T2** | Send (mail, message, post) | **Your approval, every time** |
| **T3** | Delete | **Your approval** + file list shown + goes to trash, not oblivion |
| **T4** | Pay / spend money | **Never auto.** Explicit approval only, no exceptions |
| **T5** | Read secrets, delete logs, bypass policy | **Blocked. Always.** |

Plus: sandbox confinement, a hash-chained audit log Sarix cannot quietly
edit, a file-based kill switch checked before every step, dry-run previews,
local-first storage with telemetry off by default, and no fake undo — if
something can't be undone, Sarix says so before doing it.

We will never claim "100% prompt-injection-proof" — nobody honest can. What
we promise is defence in depth: goal lock, policy tiers, approval gates,
audit, and a kill switch. A prompt injection that reaches a T2+ action is
treated as a security bug (see `SECURITY.md`). The safety layer will never
be paywalled.

## Honest limitations of v0.1.0

This is an alpha. What does not work yet is labelled, not hidden:

- **Verified on Linux only.** Windows (UI Automation) and macOS
  (Accessibility) adapters exist but are **untested on real machines**;
  their labels change only when real-machine tests pass.
- **Android companion** covers approval/kill-switch; full phone operation
  is not in this release.
- **Desktop app (Tauri)** is a scaffold; the build is untested.
- **Full desktop clicking / mouse control** is not verified against a real
  Chrome session end-to-end; browser extraction is read-only.
- **Model live-call metering** is pending live-key verification; the offline
  rule engine is fully verified.
- **Encryption** of the local store currently uses a custom HMAC-based
  construction, not AES/SQLCipher — do not treat it as bank-grade. Moving to
  standard AEAD/SQLCipher is on the roadmap.
- **Mail sending** is gated: drafts work today; live SMTP sending requires
  your configuration and explicit approval per send.
- The open-source brand is **OpenSarix**; see TRADEMARK.md for name use.
  This project is not affiliated with similarly named products.
- **"Quantum-inspired", said honestly:** Sarix uses quantum-*inspired*
  engineering — parallel plan exploration ("superposition"), collapse of
  many candidate plans into one permitted action at the approval gate, and
  plan scoring/pruning ("interference"). It does **not** run on a quantum
  computer, and we will not say "quantum-powered" until a real QPU is in
  the production loop. Likewise, the architecture is built to scale, but
  we make no AGI/ASI claim — that word is earned with benchmark proof or
  not used at all.

## What's next

Real-machine verification (Windows/macOS/Android), standard AEAD encryption,
live model metering, a tested Tauri desktop build, and a larger public
benchmark with head-to-head comparisons. Progress is tracked in the
repository (`WAVE*.md`, `docs/`).

## Contributing

Issues and pull requests are welcome — see `CONTRIBUTING.md`. Security
reports: see `SECURITY.md`. If you find a way for an injected prompt to
reach a T2+ action, that is a security bug and we want to hear about it.

---

*OpenSarix v0.1.0 — built in the open, numbers included. Rule Every Screen.*
