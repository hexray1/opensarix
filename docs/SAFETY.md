# Sarix Safety

**OpenSarix — Rule Every Screen.** Your screen, your rule: that only
means something if the operator cannot act beyond your permission. This
document is the contract.

## The core principle

**The model proposes; a separate deterministic policy engine decides.**
The policy engine (`sarix/policy.py`) is plain code with no model in
the loop. A model — local or cloud, compromised or confused — can
never approve its own actions, raise its own tier, or talk its way
past a gate.

## Approval tiers T0–T5

Every action is classified before it runs:

| Tier | What | Rule |
|---|---|---|
| **T0** | Read / find / list / fetch / extract | Auto-allowed, always audited |
| **T1** | Reversible write: rename, draft, sandbox write | Auto-allowed, always audited, undoable |
| **T2** | Send: mail, message, post | **Your approval, every time** — exact recipient and exact final text |
| **T3** | Delete | **Your approval** + file list shown + moves to trash, never oblivion |
| **T4** | Pay / spend money | **Never auto-allowed.** Explicit approval only, no exceptions |
| **T5** | Read secrets, delete audit logs, bypass policy | **Blocked. Always.** No approval unlocks it |

Two hardenings worth knowing:

- **Unknown actions fail safe.** An action kind the policy does not
  recognise is treated as needing approval (the most conservative
  approval tier), never waved through.
- **Back doors are checked by target, not just by action name.**
  Reading a credential file through a generic file-read is still T5.
  Deleting or overwriting the audit log, the policy, or the kill
  switch is T5 whatever the action is called.

## The sandbox jail

File operations (`sarix/linux_op.py`) are confined to a sandbox
directory. Paths that resolve outside it — absolute paths, `../`
escapes, symlinks pointing out — are rejected and reported, never
followed. Skill implementations enforce the same jail
(`sarix/skills_impl.py` resolves every path inside the sandbox before
touching it).

## Audit log

Every event is appended to a JSON-Lines log (`sarix/audit.py`) where
each entry carries a SHA-256 hash chained to the previous entry.
Editing, deleting, or reordering history breaks the chain, and
`verify()` reports where. Secret-looking values are masked before they
reach the log. Deleting the log itself is a T5 action: blocked.

## Kill switch

`sarix/killswitch.py` is a single file: if it exists, Sarix is stopped.
It is checked before every step of a task, so a stop lands mid-task,
not after it. Because it is file-based, another process can trip it —
including the phone companion's kill-switch button
([Android Companion](ANDROID-COMPANION.md)) — and saying "ruk",
"stop", or "band karo" trips it from the CLI.

## Dry-run

`--dry-run` prints the full plan with the policy decision for every
step and executes nothing. If a plan surprises you, nothing has
happened yet. Approval-tier steps can be auto-approved for one
invocation with `--yes`; that flag is never implied and never
persisted.

## Drafts never send themselves

Mail and WhatsApp skills produce drafts and links for your review.
Sending mail is T2 and passes through approval gates in
`sarix/mail_transport.py` / `sarix/mail_gmail.py` (see
[Mail](MAIL.md)). The WhatsApp skill is manual-send-only by
construction: you open the link and press Send yourself. There is no
bulk-messaging path.

## Local-first, keys stay yours

- Memory (SQLite), audit logs, and configuration stay on your machine.
- Model keys are read from environment variables, never printed,
  never logged, never committed. No key means the offline rule engine
  runs — Sarix does not phone home to compensate.
- Telemetry is off by default. Screenshots and voice are never
  telemetry.
- The encrypted store (`sarix/crypto_store.py`, `sarix/crypto_box.py`)
  states its construction and limits plainly in [Crypto](CRYPTO.md) —
  including what it is *not*.

## Honest limits

- **No agent is 100% prompt-injection-proof**, and Sarix does not claim
  to be. The defence is depth: goal lock, policy tiers, approval
  gates, sandbox, audit, kill switch. A prompt injection that reaches
  a T2-or-higher action is treated as a security bug — see
  [SECURITY.md](../SECURITY.md).
- **Approval is only as good as the approver.** Read the exact action
  on the approval card; that is what will run.
- **Untested means untested.** Platform adapters that have not run on
  real Windows/macOS hardware are labelled as such until verified with
  the [machine test kit](MACHINE-TEST-KIT.md).
- **No fake undo.** If an action cannot be undone, Sarix says so
  before doing it.

## The standing promise

The Shield — policy, audit, kill switch — is open source under
Apache-2.0 and will never be paywalled. Safety is the product, not the
upsell.
