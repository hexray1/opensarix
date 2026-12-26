# Security Policy

Sarix operates a computer on your behalf. That makes security the product,
not a feature. This document states the safety model, what counts as a
vulnerability, and how to report one.

## The core rule

> **The model only proposes actions. A separate, deterministic policy engine
> decides. The model can never approve its own actions.**

Every action passes through `PolicyEngine.decide()` before execution, is
checked against the kill switch before every step, and is written to a
hash-chained audit log.

## Approval tiers

| Tier | Actions | Rule |
|------|---------|------|
| **T0** | Read: file read/list/find, web fetch/extract, OCR | Auto-allowed, always audited |
| **T1** | Reversible write: rename, sandbox file write, mail **draft** | Auto-allowed, always audited, undoable |
| **T2** | Send: mail send, message, post, publish | Requires explicit user approval for the exact recipient and content |
| **T3** | Delete | Requires explicit user approval with the exact file list shown; files move to a trash folder, they are not destroyed |
| **T4** | Pay / spend / purchase | **Never auto-approved.** Explicit approval only, every single time |
| **T5** | Read secrets/credentials, delete or edit audit logs, disable policy or kill switch | **Blocked unconditionally** |

Additional invariants:

- **Sandbox confinement** — file actions are confined to the configured
  sandbox directory. Absolute paths and `../` escapes outside it are rejected.
- **Kill switch** — a file-based switch (`KillSwitch.trip()`) checked before
  every step, so a second process or the user can halt execution immediately.
- **Audit chain** — each audit event carries the SHA-256 hash of the previous
  event. `AuditLog.verify()` detects edits, deletions, and reordering.
- **Secrets** — API keys are read from environment variables only, are never
  printed, logged, or written to the audit log or memory, and T5 blocks any
  action that tries to read credential files.
- **Local-first** — memory and audit data stay on the user's machine.
  Telemetry is off by default; screenshots and voice are never telemetry.
- **Dry-run** — `--dry-run` shows the plan and policy decisions with zero
  side effects.

## Prompt injection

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
- MCP server executing tools without the same policy checks as the CLI

Not vulnerabilities (by design): T0/T1 actions executing automatically inside
the sandbox; the offline rule engine giving a wrong *answer* (correctness bug,
please file normally); attacks requiring the attacker to already have local
code execution as the user.

## Reporting a vulnerability

**Please do not open a public issue for a security vulnerability.**

1. Use the repository's private vulnerability reporting (GitHub Security
   Advisories → "Report a vulnerability") if available.
2. Otherwise, contact the maintainer privately through the contact listed in
   the repository profile, with the subject line `Sarix security report`.

Include, as far as you can:

- Affected version / commit and platform
- The tier or invariant you believe is broken
- Minimal reproduction steps (a failing test is gold)
- Impact: what an attacker gains, and what access they need first

## Our commitment

- Acknowledge reports within **72 hours**.
- Confirm or refute with a reproduction, and keep you updated at least weekly
  until resolution.
- Fix security issues before feature work; ship the fix with a regression test.
- Credit reporters in the release notes (unless you ask us not to).
- Publish an honest post-incident note for any issue that affected users —
  what happened, what data/actions were involved, what changed. No silent fixes
  for user-affecting security bugs.

## Supported versions

Wave 1 is alpha software. Security fixes land on the latest release line only;
please test against the newest version before reporting.

## Safe-harbour

Good-faith security research against your own installation is welcome. Do not
access other people's data, degrade shared services, or exfiltrate secrets to
prove a point — a local reproduction is always enough.
