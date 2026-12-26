<div align="center">

<img src="assets/banner.svg" alt="OpenSarix — Rule Every Screen" width="100%">

# OpenSarix

### Sarix — Sovereign Screen Operator

**Rule Every Screen.** 👑

*You say the task. Sarix plans it, checks it against a hard safety policy,
does it inside a sandbox, verifies the result, and writes a tamper-evident
audit log of everything it did.*

**Tum bolo, operator kaam kare. Screen tumhari, raj tumhara.**
*(You speak, the operator works. Your screen, your rule.)*

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![CI](https://github.com/hexray1/opensarix/actions/workflows/ci.yml/badge.svg)](https://github.com/hexray1/opensarix/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Tests: 859 passing](https://img.shields.io/badge/tests-859%20passing-brightgreen.svg)](#benchmark--tests)
[![Benchmark: 171/171](https://img.shields.io/badge/benchmark-171%2F171-brightgreen.svg)](#benchmark--tests)
[![Dependencies: 0](https://img.shields.io/badge/dependencies-0-success.svg)](#install)
[![Version: 0.1.0 alpha](https://img.shields.io/badge/version-0.1.0%20alpha-orange.svg)](#honest-status--read-this-first)

**by [Infinex](https://infinexai.vercel.app)**

[60-second demo](#60-second-demo) ·
[Install](#install) ·
[Features](#features) ·
[Architecture](#architecture) ·
[Safety](#safety--the-whole-point) ·
[Benchmark](#benchmark--tests) ·
[Honest status](#honest-status--read-this-first) ·
[Roadmap](#roadmap) ·
[FAQ](#faq) ·
[हिंदी / Hinglish](#हिंदी--hinglish)

</div>

---

## Why Sarix exists

AI agents can click, type, send, delete and pay. Most of them ask you to
trust a black box: no permission model you can read, no audit trail you can
verify, no kill switch you control, and a subscription tax for the privilege.

Sarix is the opposite bet:

- **Permission first.** A deterministic policy engine — not the model —
  decides what is allowed. The model proposes; the Shield disposes.
- **Receipts, always.** Every action lands in a SHA-256 hash-chained audit
  log. Tamper with it and verification tells you where the chain broke.
- **Local-first, zero dependencies.** Pure Python 3.12 standard library.
  No `pip install`, no supply-chain roulette, nothing leaves your machine
  by default.
- **Your language.** Hindi, Hinglish and English intent parsing out of the
  box: *"report file dhundho"*, *"naam badlo old.txt se new.txt"*,
  *"ruk"* — it just works, offline, with no API key.
- **Honest numbers.** 859 tests passing, 171/171 on our local benchmark —
  and a [limitations section](#honest-status--read-this-first) that says
  plainly what is *not* proven yet. No inflated claims, ever.

> If it's not listed under "works", assume it doesn't — yet. We would rather
> ship a small thing that is true than a big thing that is marketing.

---

## 60-second demo

Every command below was run and verified on 26 Dec 2026 (Linux, Python
3.12.3). Copy, paste, watch it work:

```bash
git clone https://github.com/hexray1/opensarix.git
cd opensarix

# Seed a throwaway sandbox with two files
mkdir -p /tmp/sarix-demo
echo "quarterly sales report" > /tmp/sarix-demo/report.txt
echo "hello" > /tmp/sarix-demo/old.txt

# 1. Dry-run: see the plan + policy decision, touch nothing
python3 -m sarix.cli do "report file dhundho" --dry-run --sandbox /tmp/sarix-demo

# 2. Actually find the file (Hinglish works)
python3 -m sarix.cli do "report file dhundho" --sandbox /tmp/sarix-demo

# 3. Rename it (reversible, Tier 1 — auto, always audited)
python3 -m sarix.cli do "naam badlo old.txt se new.txt" --sandbox /tmp/sarix-demo

# 4. Draft a mail — draft only, sending always needs your approval (Tier 2)
python3 -m sarix.cli do "mail draft karo team@example.com ko" --sandbox /tmp/sarix-demo

# 5. Extract data from a web page (read-only, Tier 0)
python3 -m sarix.cli do "website se data nikalo https://example.com" --sandbox /tmp/sarix-demo

# 6. Stop everything, right now
python3 -m sarix.cli do "ruk" --sandbox /tmp/sarix-demo
```

Real output from step 2:

```text
🟢 Sarix — task: report file dhundho
   Sandbox: /tmp/sarix-demo
   Intent: file_find (confidence 0.95)
   Plan:
     1. [file_find] Sandbox me 'report' dhundho
   ✅ Sandbox me 'report' dhundho
      report.txt
✅ Mil gayi: report.txt
```

And the proof, in two commands:

```bash
python3 -m sarix.bench_osworld        # → total=171 passed=171 failed=0
python3 -m unittest discover -s tests # → Ran 772 tests … OK (skipped=1)
```

---

## Install

Requirements: **Python 3.10+**. That's the whole list — Sarix core is
**standard-library only, zero dependencies**.

```bash
git clone https://github.com/hexray1/opensarix.git
cd opensarix
python3 -m sarix.cli --help
```

> ⚠️ **Do not `pip install sarix`** — that PyPI package is an unrelated
> project by someone else. OpenSarix is installed from this repo.

Optional model keys (bring your own; everything above works offline
without them — a deterministic rule engine is the fallback):

```bash
export NVIDIA_API_KEY="..."      # or GEMINI_API_KEY / OPENAI_API_KEY
export OPENROUTER_API_KEY="..."  # or OLLAMA_HOST for a local model
```

Keys are read from the environment and never printed or logged. Never
commit them.

---

## CLI reference

```bash
python3 -m sarix.cli do "<task>" [--dry-run] [--yes] [--sandbox PATH]
python3 -m sarix.cli bench run [--sandbox PATH]   # core bench: 52/52
python3 -m sarix.cli skill list                   # bundled skills
python3 -m sarix.cli mcp serve                    # MCP server (stdio)
python3 -m sarix.cli --help
```

| Flag | Meaning |
|------|---------|
| `--dry-run` | Show the exact plan and policy decisions; execute nothing |
| `--yes` | Auto-approve approval-gated steps — **only** with this explicit flag |
| `--sandbox PATH` | Confine file actions to this folder (default: repo `sandbox/` or `$SARIX_SANDBOX`) |

Without `--yes`, approval steps ask in the terminal; with no terminal they
**stop and wait** — Sarix never silently approves its own actions.

Example tasks it understands today (Hindi / Hinglish / English):

```text
report file dhundho                     find the report file
naam badlo old.txt se new.txt           rename old.txt to new.txt
mail draft karo team@example.com ko     draft a mail to team@example.com
website se data nikalo https://…        extract data from https://…
ruk / stop / band karo                  stop everything
```

---

## Features

Status key: ✅ verified working · 🧪 code + tests exist, real-machine proof
pending · 🚧 roadmap. We label honestly — see
[Honest status](#honest-status--read-this-first) for the full picture.

| Capability | Status | Notes |
|------------|:------:|-------|
| CLI operator loop (plan → policy → execute → verify) | ✅ | Dry-run preview, kill switch checked before every step |
| Hindi / Hinglish / English intent parsing | ✅ | Offline rule engine; no API key needed |
| Sandboxed Linux file operator | ✅ | Find / rename / read / write / list inside the sandbox only; paths outside are rejected; delete = move to trash, never obliterate |
| Read-only web extraction | ✅ | Title, text, links, forms; `file://` and `data:` pages work offline |
| Policy engine — the Shield (T0–T5) | ✅ | Deterministic; the model can never approve its own actions |
| Hash-chained audit log | ✅ | SHA-256 chained; `verify()` pinpoints tampering |
| Kill switch | ✅ | File-based, so another process (or your phone) can stop Sarix too |
| Local memory | ✅ | SQLite remember/recall, task history, routine suggestions; local-first |
| MCP server | ✅ | stdio JSON-RPC 2.0 — `sarix_do`, `sarix_policy_check`, `sarix_audit_verify`, `sarix_stop` |
| Model router (BYOK) | 🧪 | NVIDIA / Gemini / OpenAI / OpenRouter / Ollama wiring + cost meters tested with fakes; **no live provider call yet** — key pending ([docs/MODEL-LIVE.md](docs/MODEL-LIVE.md)) |
| OCR (Hindi + English) | ✅ | Real tesseract 5.3.4 with `hin` pack verified on the authoring VM; `scripts/install-ocr.sh` sets it up user-space, no sudo. Missing binary → honest error, never invented text |
| Voice (Hindi/Hinglish/English) | 🧪 | File-based TTS + STT verified live; **no microphone** on the build machine, so live mic / wake-word / streaming are untested ([docs/VOICE-LIVE.md](docs/VOICE-LIVE.md)) |
| CDP browser control (screenshot / PDF / network / DOM) | 🧪 | Proven against a fake CDP server with real RFC 6455 framing; **real Chrome unverified** — no Chrome on the build VM ([docs/CDP-DEEP.md](docs/CDP-DEEP.md)) |
| Windows operator (UI Automation) | 🧪 | Written against documented pywinauto APIs; **never run on Windows yet** |
| macOS operator (Accessibility) | 🧪 | Written against documented pyobjc APIs; **never run on macOS yet** |
| Android companion | 🧪 | Local **web** companion (approval cards, kill switch, status) — not a native app, not a phone operator; real-phone test pending ([docs/ANDROID-COMPANION.md](docs/ANDROID-COMPANION.md)) |
| Mail sending (SMTP / Gmail) | 🧪 | Triple-gated (config + exact-message approval + explicit non-dry-run); **no live send yet** — drafts are the default ([docs/MAIL.md](docs/MAIL.md)) |
| Encrypted store | 🧪 | Custom HMAC-based construction (PBKDF2 600k + HKDF). Honestly: **not AES, not SQLCipher** — real AEAD is roadmap ([docs/CRYPTO.md](docs/CRYPTO.md)) |
| Desktop shell (Tauri 2) | 🧪 | Scaffold + IPC wiring; **build untested** — no Rust toolchain on the authoring VM ([docs/TAURI-BUILD.md](docs/TAURI-BUILD.md)) |
| Overlay UI | ✅ | Standalone black + acid-lime page: task input, replay timeline, timer, visible kill-switch button, zero external CDN |
| Benchmark harness | ✅ | 171 local offline tasks, failures reported, never hidden |

### Bundled skills

`python3 -m sarix.cli skill list` shows all 8 playbooks in
[`skills/`](skills/):

| Skill | What it does |
|-------|--------------|
| [`files`](skills/files/SKILL.md) | Find, rename, read, organise sandbox files |
| [`web-extract`](skills/web-extract/SKILL.md) | Pull structured data from pages |
| [`mail-draft`](skills/mail-draft/SKILL.md) | Draft mail (sending needs approval) |
| [`csv-excel`](skills/csv-excel/SKILL.md) | Inspect and clean CSV/spreadsheet data |
| [`excel-xlsx`](skills/excel-xlsx/SKILL.md) | Excel/XLSX workflows |
| [`tally-gst`](skills/tally-gst/SKILL.md) | Tally + GST workflows for Indian offices |
| [`tally-gst-note`](skills/tally-gst-note/SKILL.md) | Tally + GST working notes |
| [`whatsapp-web-draft`](skills/whatsapp-web-draft/SKILL.md) | WhatsApp Web message drafts (draft-only) |

---

## Architecture

Seven layers — Senses, Brain, Hands, Memory, Shield, Mesh, Evolution.
The non-negotiable rule: **the Brain proposes, the Shield decides, the
Hands obey, and everything is audited.**

```mermaid
flowchart TD
    U["👤 You<br/>Hindi · Hinglish · English"] --> CLI["CLI / Overlay UI / MCP / Companion"]
    CLI --> BRAIN["🧠 Brain<br/>intent parsing · planner · model router (BYOK)"]
    BRAIN -->|"proposes actions"| SHIELD{"🛡️ Shield<br/>policy engine T0–T5"}
    SHIELD -->|"T0–T1 auto · T2–T4 your approval"| HANDS["✋ Hands<br/>sandboxed files · web extract · CDP · skills"]
    SHIELD -->|"T5"| BLOCK["⛔ Blocked. Always."]
    HANDS --> VERIFY["✔️ Verifier<br/>did it actually work?"]
    VERIFY --> AUDIT["📜 Audit log<br/>SHA-256 hash-chained"]
    SHIELD --> AUDIT
    HANDS <--> MEMORY["💾 Memory<br/>local SQLite · encrypted store"]
    SENSES["👁️ Senses<br/>OCR hin+eng · vision · voice (file-based)"] --> BRAIN
    KILL["🛑 Kill switch<br/>'ruk' · file · companion"] -.->|"checked before every step"| SHIELD
```

| Layer | Job | Where |
|-------|-----|-------|
| 👁️ Senses | OCR, vision, voice input | `sarix/ocr*.py`, `sarix/vision.py`, `sarix/voice*.py` |
| 🧠 Brain | Intent, planning, model routing | `sarix/intent.py`, `sarix/core.py`, `sarix/router.py` |
| ✋ Hands | Sandboxed execution | `sarix/linux_op.py`, `sarix/browser_op.py`, `sarix/cdp*.py`, `skills/` |
| 💾 Memory | Local recall + history | `sarix/memory.py`, `sarix/crypto_*.py` |
| 🛡️ Shield | Policy, approval, audit, kill switch | `sarix/policy.py`, `sarix/audit.py`, `sarix/killswitch.py` |
| 🕸️ Mesh | MCP server, phone companion | `sarix/mcp_server.py`, `sarix/companion.py` |
| 🌱 Evolution | Benchmarks, comparison harness | `sarix/bench*.py` |

---

## Language architecture

Every language has one job. One signed action protocol
([protocol/PROTOCOL.md](protocol/PROTOCOL.md)) ties them together, with
cross-language test vectors in `protocol/vectors.json`.

| Language | Job | Where |
|---|---|---|
| Python | The brain — planner, policy, audit, MCP, skills | `sarix/` |
| TypeScript | SDK + CLI for JavaScript developers | `packages/typescript/` |
| Rust | Speed core — policy + audit hash-chain crate | `crates/sarix-core/` |
| Go | Cloud device-mesh relay | `services/relay/` |
| Kotlin | Android companion (approval, kill switch) | `android/` |
| Swift | macOS menu-bar companion | `macos/` |
| C++ | Native frame analysis (changed-region detection) | `native/` |
| Shell / PowerShell | Installers | `install.sh`, `install.ps1` |
| SQL | Memory, audit, approvals schema | `sql/schema.sql` |
| HTML/CSS/JS | Overlay, companion, replay UI | `ui/` |

Status is labelled honestly per component: Python, TypeScript, C++, SQL
and Shell are built and tested here; Rust, Go, Kotlin and Swift code is
complete but awaits its first compile on the right machine — each
component README says so plainly.

## Safety — the whole point

Agents are powerful; power without permission is just risk with good
branding. Every Sarix action is classified before it runs:

| Tier | What | Rule |
|------|------|------|
| **T0** | Read / look / extract | Auto — always audited |
| **T1** | Reversible write (rename, draft, sandbox write) | Auto — always audited, undoable |
| **T2** | Send (mail, message, post) | **Your approval, every time**, on the exact final text |
| **T3** | Delete | **Your approval** + file list shown + goes to trash, not oblivion |
| **T4** | Pay / spend money | **Never auto.** Explicit approval only, no exceptions |
| **T5** | Read secrets, delete logs, bypass policy | **Blocked. Always.** |

Plus, by construction:

- **Sandbox first** — file actions are confined to the sandbox directory;
  escape attempts are rejected.
- **Audit everything** — a hash-chained log Sarix itself cannot quietly edit.
- **Kill switch** — one word ("ruk"), one file, one companion button;
  checked before every step.
- **Dry-run** — see the exact plan and policy decisions before anything happens.
- **Local-first** — memory and logs stay on your machine. Telemetry is off
  by default; screenshots and voice are never telemetry.
- **No fake undo** — if something can't be undone, Sarix says so before doing it.
- **The safety layer will never be paywalled.** If a paid cloud/team layer
  ever exists, the Shield stays free and open. That's a founding rule.

We will never claim "100% prompt-injection-proof" — nobody honest can.
What we promise is defence in depth: goal lock, policy tiers, approval
gates, audit, and a kill switch. A prompt injection that reaches a T2+
action is treated as a security bug (see [SECURITY.md](SECURITY.md)).

---

## Benchmark & tests

We publish numbers, including the embarrassing ones. Verified 26 Dec 2026,
Linux VM, Python 3.12.3, offline tasks:

| Metric | Result | Reproduce |
|--------|--------|-----------|
| Local benchmark (171 tasks) | **171/171 passed**, 0 failed, ~2.0s | `python3 -m sarix.bench_osworld` |
| Core benchmark (52 tasks) | **52/52 passed** | `python3 -m sarix.cli bench run` |
| Test suite | **859 passed**, 1 skipped (860 ran, ~46s) | `python3 -m unittest discover -s tests` |

Benchmark coverage by category: intent 23 · policy 29 · file 25 ·
browser 20 · memory 17 · skills 18 · safety 10 · core 8 · vision 6 ·
router 5 · osworld-format 4 · audit 3 · compare 3.

Honest framing: this is **our own local, offline task suite** — real tasks
against real code, but not an OSWorld leaderboard score and not a
comparison against other agents. The harness includes an OSWorld-format
adapter and a comparison-report format that *rejects inflated numbers*;
running other agents through it is on the roadmap. Until then, treat every
performance claim about Sarix — including ours — as "proven locally,
unproven in the wild". That is the deal.

---

## Honest status — read this first

Sarix is **alpha (v0.1.0)**: a working, tested core — not a finished
product. Exactly where we are:

- 🧪 **Windows & macOS operators are untested.** The adapters are written
  against documented APIs (pywinauto UIA / pyobjc AX) with tests on
  headless Linux, but they have **never run on a real Windows or Mac**.
  Labels in code say so (`tested_status`). Community beta machines needed.
- 🧪 **Android is a local web companion, not an app.** Approval cards,
  kill switch and status in your phone browser. No native app, no push
  notifications, no controlling other apps — and no real-phone test yet.
- 🧪 **Voice has no live microphone yet.** Hindi TTS + STT are verified
  file-to-file; the build machine has no mic/speaker, so wake-word and
  streaming STT are unproven.
- 🧪 **No live model call yet.** The BYOK router and cost meters are
  tested with fakes; no provider key was available, so there are **no
  real cost/latency numbers** — only estimates, labelled as such.
- 🧪 **Real Chrome is unverified.** CDP screenshot/PDF/network/DOM logic
  passes against a fake CDP server; a real-Chrome checklist is in
  [docs/CDP-DEEP.md](docs/CDP-DEEP.md).
- 🧪 **Mail has never been sent live.** Drafts work; sending is
  triple-gated and awaits real SMTP/Gmail config + human approval.
- 🧪 **Encryption is a custom construction**, not AES/SQLCipher. It is
  documented as such in [docs/CRYPTO.md](docs/CRYPTO.md); a real AEAD
  backend is roadmap, and the envelope format is versioned for migration.
- 🧪 **Desktop (Tauri) build is untested** — scaffold and IPC wiring only.
- ℹ️ **Trademark note.** The open-source brand is **OpenSarix**.
  Forks must ship under their own name — see [TRADEMARK.md](TRADEMARK.md).

Wave history: Wave 1 — 180 tests, bench 52/52 · Wave 2 — 472 tests,
bench 125/125 · **Wave 3 — 771 tests, bench 171/171** (all verified
25–26 Dec 2026).

---

## "Quantum-inspired", said honestly

Sarix uses **quantum-inspired** engineering. It does **not** run on a
quantum computer, and we will never say "quantum-powered" until a real QPU
is in the production loop. What the words mean in code:

- **Superposition** → parallel plan exploration: generate several plans,
  score them, pick the safest fast one.
- **Collapse** → the approval gate: many possible actions collapse into one
  permitted action through the policy engine.
- **Interference** → plan scoring/pruning: bad plans cancel out before execution.
- **Tunneling** → API-first shortcuts: if there's an API/MCP path, Sarix
  takes it instead of clicking through ten screens.
- **Entanglement** → device mesh with CRDT sync (roadmap).

Same honesty rule for intelligence claims: Sarix is an operator with an
ASI-*ready* architecture. It is **not ASI**, and we won't use that word as
a claim until benchmarks — not vibes — say otherwise.

---

## Roadmap

Next, in order (labels only change when real-machine tests pass):

1. **Real-machine proof** — Windows UIA + macOS AX + Android companion on
   actual hardware (community beta).
2. **Live voice** — microphone, wake-word, streaming STT on a real device.
3. **Real Chrome CDP** — screenshot/PDF/network against a live browser,
   logged-in session gate.
4. **Real AEAD encryption** — SQLCipher / AES-GCM replacing the custom
   construction; signed audit anchor.
5. **Live model verification** — first real BYOK call with true
   cost/latency numbers.
6. **First live mail send** — with config, approval, and receipts.
7. **Tauri desktop build** — on a machine with Rust + WebKitGTK.
8. **External benchmarks** — OSWorld/Windows tasks and head-to-head
   comparison reports against other agents.
9. **Trademark clearance** — India Class 9/42 professional search before
   commercial launch.

---

## FAQ

**Do I need an API key?**
No. Intent parsing, files, web extraction, policy, audit, memory and MCP
all run offline with zero dependencies. Keys only unlock model-powered
planning (BYOK: NVIDIA, Gemini, OpenAI, OpenRouter, or local Ollama).

**Can Sarix delete my files or send mail behind my back?**
No. Delete is T3 (your approval + trash, never obliteration), send is T2
(your approval on the exact text, every time), pay is T4 (never auto),
and reading secrets or deleting logs is T5 (blocked always). File actions
are jailed to the sandbox folder.

**Does it work on Windows / Mac / Android?**
Not proven yet — see [Honest status](#honest-status--read-this-first).
Adapters and a web companion exist with tests, but real-machine proof is
roadmap item #1. Linux is the verified platform today.

**Is my data sent anywhere?**
No, by default. Memory, audit logs and files stay on your machine.
Network happens only when you ask for a web task or configure a model
provider. Telemetry is off by default.

**Why not just use a bigger agent framework?**
Use whatever works for you. Sarix's bet is different: permission tiers you
can read, an audit chain you can verify, a kill switch you own, Hindi/
Hinglish first-class, and zero dependencies. If that matters to you,
welcome home.

**Can I build a business on it?**
Yes — Apache-2.0, patent grant included. The name "Sarix" and the logo
are not licensed; ship your fork under your own name
([TRADEMARK.md](TRADEMARK.md)).

**Is it ASI / quantum-powered?**
No, and we won't claim either until benchmarks and hardware say so. See
["Quantum-inspired", said honestly](#quantum-inspired-said-honestly).

---

## हिंदी / Hinglish

**Sarix kya hai?** Ek open-source Sovereign Screen Operator — tum task
bolo (Hindi, Hinglish ya English me), Sarix plan banata hai, safety policy
se check karta hai, sandbox ke andar kaam karta hai, result verify karta
hai, aur har action ka tamper-evident audit log likhta hai.

**Sabse badi baat — permission.** Mail bhejna, delete karna, paisa kharch
karna: ye sab tumhari approval ke bina **kabhi nahi** hota. Secret padhna
ya log delete karna hamesha blocked hai. "Ruk" bolte hi sab ruk jaata hai.

**Chalana kitna mushkil hai?** Python 3.10+ chahiye, bas. Koi
`pip install` nahi, koi API key zaroori nahi — offline bhi chalta hai.

```bash
git clone https://github.com/hexray1/opensarix.git
cd opensarix
python3 -m sarix.cli do "report file dhundho" --dry-run
python3 -m sarix.cli do "ruk"
```

**Sachhi seema (jhooth nahi bolenge):** Windows/Mac operator code likha
hai par asli machine par test nahi hua. Android par abhi sirf local web
companion hai, native app nahi. Voice file-based verify hui hai, live mic
test baaki hai. Model ki live call key milne par hogi. Linux par sab
verify hai: **859 test pass, benchmark 171/171** (26 Dec 2026).

Screen tumhari, raj tumhara. 👑

---

## Contributing

PRs welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). We use DCO sign-off,
not a CLA, on purpose: the license will never be changed under you.
Especially wanted: Windows/Mac/Android real-machine testers (roadmap #1).

Security issue? Read [SECURITY.md](SECURITY.md) first — please don't open
a public issue for a vulnerability.

## License & trademark

Code is **Apache-2.0** — see [LICENSE](LICENSE). Use it, fork it, build a
business on it. The patent grant and trademark reservation in Apache-2.0
are exactly why we chose it.

The **name "Sarix" and the Sarix logo are not licensed** — see
[TRADEMARK.md](TRADEMARK.md). Fork freely, but ship under your own name.

---

<div align="center">

**OpenSarix** · **Sarix — Sovereign Screen Operator** · **Rule Every Screen.** 👑

Bolte hi ho gaya — with permission, proof, and a kill switch.

*by [Infinex](https://infinexai.vercel.app)*

</div>
