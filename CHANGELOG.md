# Changelog

All notable changes to **OpenSarix** (product name: **Sarix** — Sovereign
Screen Operator) are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

A note on honesty, because it is the whole point of this project: every test
and benchmark number below comes from an actual run on the stated date, on a
Linux VM with Python 3.12. Features that exist only as interfaces, scaffolds,
or untested adapters are labelled as such — never presented as working.
Waves 1–3 were internal build milestones that together make up the first
public alpha, `v0.1.0`; they were not separate public releases.

## [Unreleased]

### Added

- Professional project documentation: this changelog and `ROADMAP.md`.

## [0.1.0] - 2026-12-26

First public alpha. A working core, not a finished product. The core is
Python 3.12 standard library only — zero dependencies.

### Verification history

| Milestone | Date | Test suite | Benchmark |
|-----------|------|------------|-----------|
| Wave 1 | 2026-12-25 | 180 pass, 1 skip (tesseract not installed) | 52/52 |
| Wave 2 | 2026-12-26 | 472 pass, 2 skip | 125/125 |
| Wave 3 | 2026-12-26 | 771 pass, 1 skip (772 ran) | 171/171 |

The benchmark is local and offline. No head-to-head comparison against other
agents has been run yet, so no "best" claim is made. Reproduce the numbers:

```bash
python3 -m unittest discover -s tests -v
python3 -m sarix.bench_osworld
```

### Added

#### Wave 3 (2026-12-26)

- Hindi voice, live on the build VM: Piper TTS + Vosk STT, file-based
  (speak-to-file, transcribe-file). The VM has no microphone or speaker, so
  live mic input, wake-word, and streaming STT remain untested.
- Hindi + English OCR, live on the build VM: tesseract 5.3.4 (eng, hin, osd
  language packs) via a no-sudo, user-space install path
  (`scripts/install-ocr.sh`). When tesseract is absent, OCR reports that
  plainly instead of inventing text.
- CDP deep client (`sarix/cdp_deep.py`): screenshot, PDF, network log, DOM
  snapshot, and a logged-in-session safety gate — proven against a fake CDP
  server. Real Chrome is not installed on the build VM, so live-Chrome
  behaviour is unverified.
- Versioned crypto envelope (`sarix/crypto_box.py`): PBKDF2-HMAC-SHA256 key
  derivation with HKDF subkeys. This is a custom, stdlib-only construction —
  explicitly **not** AES, SQLCipher, or "bank-grade"; migration to a vetted
  AEAD library is on the roadmap.
- Model live-verification path (`sarix/model_live.py`): a doctor check plus
  one tiny real call per provider, with cost/latency reporting. No provider
  key was present on the build VM, so no live call has been made and no
  cost/latency number exists yet; the path is verified with fake-opener tests.
- Gmail API mail adapter and SMTP config wizard, behind the same three gates
  as all mail: environment-only config, exact-message human approval, and an
  explicit `dry_run=False`. Sending is a Tier T2 action and is never automatic.
- Local-first skill marketplace design and registry code
  (`sarix/marketplace.py`): free skills only, Ed25519-signed manifests,
  per-file SHA-256 verification, content scan, and no code execution at
  install time. Not published; there is no remote registry yet.
- Machine-test kit (`sarix/machine_kit.py`): one command to run critical
  probes on a real Windows, macOS, or Android machine. A platform is labelled
  `tested` only when every critical probe passes with evidence — simulated
  results can never change a label.
- Benchmark grown to 171 offline tasks (`sarix/bench_osworld.py`), with
  OSWorld-style task import/export and an agent-comparison report format
  (`sarix/bench_compare.py`). Existing Wave 1+2 tasks were not modified.
- Launch and release preparation documents.

#### Wave 2 (2026-12-26)

- Voice interface with barge-in state machine and Hinglish text handling
  (`sarix/voice.py`); real engines arrived in Wave 3.
- CDP browser-control client (`sarix/cdp.py`): click, type, and form actions
  behind a logged-in-session safety gate.
- Windows (UI Automation) and macOS (Accessibility) operator adapters and an
  Android companion for approval and kill switch — adapters/scaffolds only,
  **not tested on real machines**.
- Encrypted local store and audit anchoring based on a custom HMAC
  construction (superseded in shape by the Wave 3 crypto envelope; still not
  a vetted AEAD).
- Gated SMTP mail transport: approval required, dry-run by default, no fake
  "sent" results.
- Model cost/latency meters for BYOK providers.
- Deeper skills: Excel (.xlsx), Tally/GST, WhatsApp Web draft (draft only —
  sending always needs approval).
- Benchmark grown to 125 tasks (`sarix/bench2.py`), with replay export and an
  agent-comparison format.
- Tauri desktop shell scaffold and ghost-cursor overlay page. The desktop
  build itself is unverified.

#### Wave 1 (2026-12-25)

- CLI operator loop — `do "<task>"`: planner → policy check → executor →
  verifier, with dry-run preview and a kill-switch check before every step.
- Hinglish / Hindi / English intent parsing ("report file dhundho",
  "naam badlo X se Y", "mail draft karo … ko", "ruk / stop / band karo", plus
  English equivalents).
- Sandboxed Linux file operator: find, rename, read, write, list — inside the
  sandbox directory only. Paths outside the sandbox are rejected. Delete
  means move to a trash folder, never a real delete.
- Read-only browser extraction: page title, text, links, and forms. Local
  `file://` and `data:` pages work offline.
- Policy engine (the Shield), approval tiers T0–T5. The model only proposes
  actions; a separate deterministic policy engine decides. The model can
  never approve its own actions. Sending and deleting need user approval,
  paying is never automatic, and reading secrets or deleting logs is blocked
  unconditionally.
- Hash-chained audit log: every event is SHA-256 chained; tampering breaks
  the chain and `verify()` reports where.
- File-based kill switch, so another process can stop Sarix too.
- BYOK model router: NVIDIA, Gemini, OpenAI, OpenRouter, or local Ollama via
  environment keys, with a deterministic offline rule engine when no key is
  present. Keys are never printed or logged.
- Local-first SQLite memory: remember/recall and task history. Nothing leaves
  the machine by default.
- MCP server (stdio, JSON-RPC 2.0): `sarix_do`, `sarix_policy_check`,
  `sarix_audit_verify`, `sarix_stop`.
- Vision/OCR interface that reports honestly when tesseract is unavailable.
- Benchmark harness of 52 real offline tasks; failures are reported, never
  hidden.
- Standalone overlay UI with task input, replay timeline, timer, and a
  visible kill-switch button. Zero external CDN.
- Project governance files: `LICENSE` (Apache-2.0), `SECURITY.md`,
  `CONTRIBUTING.md` (DCO sign-off), and `TRADEMARK.md` (the Sarix name and
  logo are not licensed; forks ship under their own name).

### Known limitations in 0.1.0

- Verified on Linux only. Windows, macOS, and Android support is
  adapter/scaffold code that has not passed tests on real machines.
- Voice is file-based on the build VM (no microphone/speaker there); live
  mic, wake-word, and streaming STT are untested.
- CDP browser control is proven against a fake CDP server, not real Chrome.
- No live model call has been verified yet (no provider key on the build
  VM); the offline rule engine is the verified path.
- Encryption is a custom stdlib construction, not a vetted AEAD or
  SQLCipher. Do not treat it as bank-grade.
- The Tauri desktop app is a scaffold; its build is unverified.
- The open-source brand is **OpenSarix**; see TRADEMARK.md for name use.
- Sarix does not run on a quantum computer and is not ASI. "Quantum-inspired"
  describes engineering patterns (parallel plan exploration, approval-gate
  collapse); "ASI-ready" describes architecture. Neither word will be used
  as a capability claim without benchmark proof.

[Unreleased]: https://github.com/hexray1/opensarix/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/hexray1/opensarix/releases/tag/v0.1.0
