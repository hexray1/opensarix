# OpenSarix Documentation

**Sarix — Rule Every Screen.**

Sarix is an open-source **Sovereign Screen Operator**: you state the task,
Sarix plans it, checks every step against a hard safety policy, executes
inside a sandbox, verifies the result, and writes a tamper-evident audit
log of everything it did.

This index is the map. Start at the top and go as deep as you need.

## Start here

| Document | What it covers |
|---|---|
| [Getting Started](GETTING-STARTED.md) | Install (Python 3.12+, zero dependencies), first commands, dry-run, sandbox, optional model keys |
| [Architecture](ARCHITECTURE.md) | The 7 layers — Senses, Brain, Hands, Memory, Shield, Mesh, Evolution — and how a task flows through them |
| [Safety](SAFETY.md) | Approval tiers T0–T5, sandbox jail, hash-chained audit, kill switch, honest limits |
| [Skills](SKILLS.md) | The 8 bundled skill playbooks and the code behind them |
| [Benchmark](BENCHMARK.md) | The 171-task offline benchmark: what it measures, how to run it, how to read the numbers honestly |

## Deep dives

Subsystem guides, each tied to the module it documents:

| Document | Module(s) |
|---|---|
| [CDP Deep](CDP-DEEP.md) | `sarix/cdp_deep.py` — screenshot, PDF, network, DOM snapshot, login gate |
| [Crypto](CRYPTO.md) | `sarix/crypto_box.py`, `sarix/crypto_store.py` — construction and stated limits |
| [Machine Test Kit](MACHINE-TEST-KIT.md) | `sarix/machine_kit.py` — verify adapters on a real machine |
| [Mail](MAIL.md) | `sarix/mail_gmail.py`, `sarix/mail_transport.py`, `sarix/mail_wizard.py` — approval-gated sending |
| [Marketplace](MARKETPLACE.md) | `sarix/marketplace.py` — local, free, verified skill registry |
| [Model Live](MODEL-LIVE.md) | `sarix/model_live.py` — provider doctor + one tiny real call |
| [OCR](OCR.md) | `sarix/ocr.py`, `sarix/ocr_live.py` — Hindi + English OCR via tesseract |
| [Platform Ops](PLATFORM-OPS.md) | `sarix/platform_ops.py` — one operator interface, three OS adapters |
| [Android Companion](ANDROID-COMPANION.md) | `sarix/companion.py` — phone approval / kill-switch companion |
| [Tauri Build](TAURI-BUILD.md) | `desktop/` — desktop shell build guide |
| [Voice Live](VOICE-LIVE.md) | `sarix/voice.py`, `sarix/voice_live.py` — speech in/out |

## Project documents

- [README](../README.md) — overview, status, CLI examples
- [Contributing](../CONTRIBUTING.md) — DCO sign-off, how to send a patch
- [Security policy](../SECURITY.md) — reporting a vulnerability
- [Trademark](../TRADEMARK.md) — the code is Apache-2.0; the name and logo are not licensed
- [License](../LICENSE) — Apache-2.0

## The honesty rule

Every number in these docs is measured, not marketed. Where something is
untested, gated, or not built yet, the document says so in plain words.
If a claim here and the code ever disagree, the code wins — please file
an issue so the doc can be fixed.
