# Security Policy

Sarix operates a computer on your behalf. That makes security the product,
not a feature. This document states the safety model, which versions are
supported, what counts as a vulnerability, and how to report one.

## Supported versions

Sarix is pre-1.0 alpha software. Security fixes land on the latest release
line only — there are no backports to older alpha releases. Please
reproduce against the newest version (or `main`) before reporting.

| Version | Supported |
| ------- | --------- |
| 0.1.x (latest release) | ✅ Security fixes |
| Older than the latest 0.1.x | ❌ Please upgrade |
| `main` (unreleased) | ✅ Fixes land here first |

## Reporting a vulnerability

**Please do not open a public issue for a security vulnerability.**

1. Use GitHub private vulnerability reporting:
   **<https://github.com/hexray1/opensarix/security/advisories/new>**
   (repository → **Security** tab → **Report a vulnerability**).
2. If that form is unavailable, contact the maintainer privately through
   the contact listed on the repository owner's GitHub profile, with the
   subject line `Sarix security report`.

Please include, as far as you can:

- Affected version or commit, and platform (OS, Python version)
- The tier or invariant you believe is broken (see the safety model below)
- Minimal reproduction steps — a failing test is gold
- Impact: what an attacker gains, and what access they need first

**Never include a real secret in a report.** Redact keys, tokens, and
passwords before sending. If you believe a real credential of yours was
exposed through Sarix, rotate/revoke it first, then report.

### What to expect

| Step | Target |
| ---- | ------ |
| Acknowledgement of your report | Within **72 hours** |
| Confirm or refute, with a reproduction | As fast as we can; updates at least weekly until resolution |
| Fix | Before feature work; shipped with a regression test |
| Disclosure | Coordinated with you — after a fix is available, or 90 days after the report, whichever comes first |
| Credit | In the release notes, unless you ask us not to |

This is a small open-source project, so these are honest targets, not an
SLA. For any issue that affected users we publish a post-incident note —
what happened, what data/actions were involved, what changed. No silent
fixes for user-affecting security bugs.

## The core rule

> **The model only proposes actions. A separate, deterministic policy engine
> decides. The model can never approve its own actions.**

Every action passes through `PolicyEngine.decide()` before execution, is
checked against the kill switch before every step, and is written to a
hash-chained audit log.

## Safety design

### Approval tiers

| Tier | Actions | Rule |
| ---- | ------- | ---- |
| **T0** | Read: file read/list/find, web fetch/extract, OCR | Auto-allowed, always audited |
| **T1** | Reversible write: rename, sandbox file write, mail **draft** | Auto-allowed, always audited, undoable |
| **T2** | Send: mail send, message, post, publish | Requires explicit user approval for the exact recipient and content |
| **T3** | Delete | Requires explicit user approval with the exact file list shown; files move to a trash folder, they are not destroyed |
| **T4** | Pay / spend / purchase | **Never auto-approved.** Explicit approval only, every single time |
| **T5** | Read secrets/credentials, delete or edit audit logs, disable policy or kill switch | **Blocked unconditionally** |

### Invariants

- **Sandbox confinement** — file actions are confined to the configured
  sandbox directory. Absolute paths and `../` escapes outside it are rejected.
- **Kill switch** — a file-based switch (`KillSwitch.trip()`) checked before
  every step, so a second process or the user can halt execution immediately.
  The model/agent cannot reset it.
- **Audit chain** — each audit event carries the SHA-256 hash of the previous
  event. `AuditLog.verify()` detects edits, deletions, and reordering.
- **Secrets** — API keys and tokens are read from environment variables (or
  a user-named token file) only. They are never printed, logged, written to
  the audit log or memory, or shown in `repr`/`str`; output passes through
  `mask_secrets()`, and T5 blocks any action that tries to read credential
  files.
- **Local-first** — memory and audit data stay on the user's machine.
  Telemetry is off by default; screenshots and voice are never telemetry.
- **Dry-run** — `--dry-run` shows the plan and policy decisions with zero
  side effects.
- **Same policy everywhere** — the CLI, the MCP server, the companion
  approval channel, and the mail transport all go through the same policy
  checks. A new entry point that bypasses the policy engine is a
  vulnerability, not a feature.
- **Supply chain** — the Python core is standard-library only (zero runtime
  dependencies). The few build/desktop dependencies that exist (Python
  build backend, Tauri shell, GitHub Actions) are watched by Dependabot
  (`.github/dependabot.yml`).
- **Encryption, honestly** — the encrypted store uses a documented,
  stdlib-only construction (PBKDF2-HMAC-SHA256 + HKDF + encrypt-then-MAC).
  It is **not** AES/SQLCipher and has not had an independent audit; the
  construction and its limits are written down in
  [`docs/CRYPTO.md`](docs/CRYPTO.md). The safety/policy layer will never be
  paywalled.

### Prompt injection

Content Sarix reads (web pages, files, mail) is **untrusted data, not
instructions**. Defences include goal lock (the user's task is fixed before
untrusted content is read), provenance tagging, and the tier system: even a
fully successful injection cannot cross T2 without the user's approval, and
can never cross T4/T5 automatically.

We do **not** claim Sarix is "100% injection-proof" — no honest project can.
What we promise: an injection that causes a T2-or-higher action without user
approval, escapes the sandbox, reads a secret, or tampers with the audit log
is a **security vulnerability** and will be treated as one.

## What counts as a vulnerability

- Bypassing or weakening a policy tier (e.g. T2/T3/T4 executing without approval)
- Sandbox escape (reading/writing/deleting outside the sandbox directory)
- Secret disclosure (keys or credentials in logs, audit, memory, or output)
- Audit-log tampering that `verify()` fails to detect
- Kill switch not stopping execution, or being resettable by the model/agent
- Prompt injection from fetched content leading to an unapproved T2+ action
- Path traversal, symlink, or race conditions in the file operator
- MCP server, companion channel, or mail transport executing actions without
  the same policy checks as the CLI
- Approval forgery (e.g. a companion/mail approval accepted without the
  configured approval secret)

Not vulnerabilities (by design): T0/T1 actions executing automatically inside
the sandbox; the offline rule engine giving a wrong *answer* (correctness
bug, please file normally); attacks requiring the attacker to already have
local code execution as the user.

## Secrets in this repository

- Never commit `.env` files, private keys, tokens, or passwords. `.gitignore`
  blocks the common shapes, but it is a seatbelt, not a guarantee.
- Test fixtures use obviously fake values (labelled `FAKE_…`, `…EXAMPLE`,
  sequential patterns) so secret scanners and reviewers can tell them apart
  from real credentials at a glance. Keep it that way.
- If a real secret is ever committed: **rotate/revoke it immediately** —
  removing it from the latest commit is not enough, because git history and
  forks keep copies — and tell the maintainer privately so the history can
  be cleaned.

## Safe harbour

Good-faith security research against your own installation is welcome. Do not
access other people's data, degrade shared services, or exfiltrate secrets to
prove a point — a local reproduction is always enough.
