# OpenSarix SQL schema

`schema.sql` is the canonical SQLite design (schema version 1) for the
three stateful subsystems in the code. It was designed from the real
modules, not invented in the abstract:

| Code today | Storage today | In `schema.sql` |
|---|---|---|
| `sarix/memory.py` — `remember` / `recall` / `forget` | SQLite table `kv` (JSON values) | `kv`, same columns, plus JSON-validity and secret-key checks |
| `sarix/memory.py` — `record_task`, `history`, `stats`, `suggest` | SQLite table `task_history` | `task_history`, same columns, plus `ok IN (0,1)` and indexes for each query the code runs |
| `sarix/memory.py` — `routines()` | Derived: patterns with 3+ successes | `v_routines` view (the live derivation) + `routines` table (promoted form that can carry `enabled`, first/last success) |
| `sarix/audit.py` — `AuditLog` | Append-only JSON-Lines file, SHA-256 hash chain | `audit_entries` table: same `{seq, ts, event, prev_hash, hash}` chain, enforced by triggers |
| `sarix/companion.py` — `ApprovalQueue` | In-memory dict, deliberately | `approvals` table with the same fields, tiers, TTL and decide-once rule — read the warning below before using it |

## Honest limits (read first)

- **Not wired in yet.** No module reads `schema.sql` today. `memory.py`
  still creates its own `kv` / `task_history`, `audit.py` still writes
  its JSON-Lines file, and approvals are still in-memory. This file is
  the agreed design + a tested contract, so the migration, when it
  happens, is mechanical.
- **Approvals persistence changes a safety property.** `ApprovalQueue`
  is in-memory on purpose: a restart must not resurrect a pending
  approval and execute it later. If `approvals` is adopted, startup
  must expire or discard every `pending` row left from a previous run
  (and audit that), and the core must re-ask. Never execute a
  pre-restart approval.
- **Plain SQLite, not encrypted.** The Python standard library has no
  SQLCipher. Anyone who can read the database file can read it. Keep
  the file at mode `0o600` (as `memory.py` / `audit.py` already do)
  and never store secrets: `kv` refuses secret-looking key names
  (`password`, `api_key`, `token`, `secret`, `private_key`,
  `credential`, …), mirroring `memory.py`. Nested secret keys inside a
  JSON value can only be checked by the application layer.
- **Idempotent, but not a migration.** Applying the file twice is safe.
  However `CREATE TABLE IF NOT EXISTS` does not retrofit new
  constraints onto a table that already exists with an older
  definition (e.g. a live `kv` created by `memory.py`). Migrating a
  live database needs an explicit rebuild-and-copy step.
- **Audit is tamper-evident, not tamper-proof.** Triggers refuse
  UPDATE/DELETE and broken chain links, but whoever can rewrite the
  whole database can recompute the chain — the same limit `audit.py`
  documents. Real protection needs an external anchor.

## Apply

Standard library only:

```python
import sqlite3
from pathlib import Path

conn = sqlite3.connect("~/.sarix/sarix.db")   # your path here
conn.executescript(Path("sql/schema.sql").read_text(encoding="utf-8"))
```

Notes:

- `PRAGMA foreign_keys` is **per-connection** in SQLite. The schema
  sets it for the applying connection; every other connection must run
  `PRAGMA foreign_keys = ON` itself or foreign keys are not enforced.
- Journal mode is left to the caller. `PRAGMA journal_mode = WAL` is
  a reasonable choice for a long-lived local database; it is not set
  here so tests and one-off tools stay side-effect free.
- `PRAGMA user_version` is set to `1`, and `schema_meta` records
  `schema_name = opensarix`, `schema_version = 1`. Future versions
  should bump both and ship a migration, not just edit this file.
- Timestamps are ISO-8601 UTC text (`2026-12-26T04:40:52+00:00`),
  exactly what the Python modules write. Lexical order is
  chronological order for this format.

## Tables

### `kv` — key-value memory

`key` (PK), `value` (JSON text, `json_valid` checked), `created_at`,
`updated_at`. Upsert exactly as `memory.remember` does:

```sql
INSERT INTO kv (key, value, created_at, updated_at) VALUES (?, ?, ?, ?)
ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                               updated_at = excluded.updated_at;
```

### `task_history` — every attempted task

`id`, `task`, `pattern` (slot-normalised, e.g. `file dhundho <slot>`),
`ok` (0/1), `summary`, `created_at`. Indexes match the code's queries:
`(pattern, ok, id DESC)` for `routines()`, `(ok, task)` for
`suggest()`, `(created_at)` for time-window scans.

### `routines` + `v_routines`

`v_routines` is the live derivation — successful patterns with
`success_count >= 3`, latest example task/summary — identical in
meaning to `memory.routines()`. The `routines` table is the promoted,
materialised form: `pattern` (PK), `success_count` (CHECK `>= 3`, the
promotion rule itself), `failure_count`, `example_task`,
`last_summary`, `last_task_id` (FK to `task_history`, `SET NULL` on
delete), `first_success_at`, `last_success_at`, `enabled` (0/1),
timestamps. Use the view for truth; use the table when a routine needs
state (e.g. switched off) that history alone cannot express.

### `audit_entries` — hash chain

One row per `audit.py` entry: `seq` (PK, 1-based, gapless), `ts`,
`event_json` (JSON object; secrets must be masked by the application
before insert, as `audit.py` does), `event_type` (generated column
projecting `event_json.$.event`), `prev_hash`, `entry_hash` (unique).
Hashes are 64-char lowercase hex; the genesis `prev_hash` is 64
zeroes. `entry_hash` is SHA-256 over the canonical JSON of
`{seq, ts, event, prev_hash}` — the same computation as `audit.py`, so
a JSON-Lines log and this table can be cross-verified entry by entry.

Triggers enforce the chain: an insert must take the next `seq` and
link `prev_hash` to the current head; UPDATE and DELETE always abort.
Archival is therefore a deliberate export-and-replace operation, never
a quiet `DELETE`.

```sql
SELECT * FROM v_audit_head;                 -- row the next entry links to
SELECT * FROM audit_entries
 WHERE event_type = 'companion_approval_decided' ORDER BY seq;
```

### `approvals` — human decision queue

Mirrors `ApprovalQueue`: `id` is `secrets.token_hex(8)` (16 lowercase
hex chars), `title` (1–300 chars), `description` (≤ 2000),
`action_json` (JSON object or NULL), `tier` (`T0`–`T5` or NULL),
`status` (`pending` / `approved` / `rejected` / `expired`), `source`,
`created_at`, `expires_at` (TTL 10–86400 s when present),
`decided_at`, and `created_audit_seq` / `decided_audit_seq` foreign
keys into `audit_entries` — the fail-closed link `companion.py`
keeps: no approval lives or is decided without its audit entry.

Consistency is enforced in SQL: `pending` ⇒ `decided_at` and
`decided_audit_seq` are NULL; `approved`/`rejected` ⇒ `decided_at`
set; `expired` ⇒ `decided_at` NULL (as `companion.py` leaves it). A
trigger enforces decide-once and request immutability: only a
`pending` row may change, and only its `status` / `decided_at` /
`decided_audit_seq` — the title, action, tier and expiry a person is
deciding on can never be edited under them. Deleting decided rows
(queue pruning) stays allowed.

```sql
SELECT * FROM v_pending_approvals ORDER BY created_at;  -- oldest first
UPDATE approvals SET status = 'expired'
 WHERE status = 'pending' AND expires_at IS NOT NULL
   AND expires_at <= ?;                                  -- expiry sweep
```

## Views

| View | Meaning |
|---|---|
| `v_routines` | `memory.routines()`: patterns with 3+ successes, latest example |
| `v_task_stats` | `memory.stats()`: total / success / failed / success_rate |
| `v_pending_approvals` | Pending approval cards (decide-once fields hidden) |
| `v_audit_head` | Latest audit entry — the link target for the next insert |

## Tests

```bash
python3 -m unittest tests.test_sql_schema -v
```

20 tests, stdlib `unittest` + in-memory SQLite: exact table/view/
index/trigger sets, idempotent double-apply, foreign-key enforcement,
kv upsert + secret-key refusal, routines derivation at the 3-success
boundary, audit chain linking / append-only triggers, approval
lifecycle (decide-once, immutability, expiry, TTL/tier/length rules),
and an `EXPLAIN QUERY PLAN` check that the pattern lookup uses its
index.
