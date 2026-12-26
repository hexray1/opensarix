-- OpenSarix / Sarix -- canonical SQLite schema (schema version 1)
-- =====================================================================
-- One database design for the three stateful subsystems that exist in
-- the code today:
--
--   sarix/memory.py     kv memory + task_history; routines are derived
--                       from task patterns that succeeded 3+ times.
--   sarix/audit.py      append-only SHA-256 hash chain. Today it is a
--                       JSON-Lines file; audit_entries below is the
--                       same chain (seq / ts / event / prev_hash / hash)
--                       expressed as a table with the chain rules
--                       enforced by triggers.
--   sarix/companion.py  ApprovalQueue: pending -> approved / rejected /
--                       expired, tiers T0..T5, TTL 10..86400 seconds.
--                       Today the queue is deliberately in-memory only
--                       (a restart must not resurrect an approval);
--                       see sql/README.md before persisting it.
--
-- TRUTH / LIMITS
--   * Plain SQLite. The standard library has no SQLCipher, so this file
--     is NOT encrypted at rest. Keep the database file at mode 0o600
--     (as memory.py and audit.py already do) and never store secrets:
--     kv refuses secret-looking key names, mirroring memory.py.
--   * This schema is idempotent (safe to apply twice) but it does not
--     retrofit constraints onto tables that already exist with an older
--     definition: CREATE TABLE IF NOT EXISTS leaves them untouched.
--     Migrating a live database needs an explicit migration step.
--   * PRAGMA foreign_keys is per-connection in SQLite. It is set here
--     for the applying connection; every other connection must set it
--     again or foreign keys will not be enforced on that connection.
--
-- Timestamps are ISO-8601 UTC text (e.g. 2026-12-26T04:40:52+00:00),
-- exactly what memory.py / audit.py / companion.py already write.
-- Lexical comparison of that format is chronological comparison.

PRAGMA foreign_keys = ON;
PRAGMA user_version = 1;

BEGIN;

-- ---------------------------------------------------------------------
-- Schema bookkeeping
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY
          CHECK (length(trim(key)) > 0),
    value TEXT NOT NULL
);

INSERT OR IGNORE INTO schema_meta (key, value) VALUES
    ('schema_name',    'opensarix'),
    ('schema_version', '1');

-- ---------------------------------------------------------------------
-- Memory: key-value store            (sarix/memory.py: remember/recall)
-- value is JSON text, as json.dumps() writes it in memory.py.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS kv (
    key        TEXT PRIMARY KEY
               CHECK (length(trim(key)) > 0)
               -- Secret-looking key names are refused, mirroring
               -- memory.py _SECRET_MARKERS (separator-insensitive:
               -- api_key / api-key / apiKey all normalise to apikey).
               -- Nested secret keys inside the JSON value can only be
               -- checked by the application layer, as memory.py does.
               CHECK (
                   lower(replace(replace(replace(key, '_', ''), '-', ''), ' ', ''))
                       NOT LIKE '%password%'
                   AND lower(replace(replace(replace(key, '_', ''), '-', ''), ' ', ''))
                       NOT LIKE '%passwd%'
                   AND lower(replace(replace(replace(key, '_', ''), '-', ''), ' ', ''))
                       NOT LIKE '%apikey%'
                   AND lower(replace(replace(replace(key, '_', ''), '-', ''), ' ', ''))
                       NOT LIKE '%token%'
                   AND lower(replace(replace(replace(key, '_', ''), '-', ''), ' ', ''))
                       NOT LIKE '%secret%'
                   AND lower(replace(replace(replace(key, '_', ''), '-', ''), ' ', ''))
                       NOT LIKE '%privatekey%'
                   AND lower(replace(replace(replace(key, '_', ''), '-', ''), ' ', ''))
                       NOT LIKE '%credential%'
               ),
    value      TEXT NOT NULL
               CHECK (json_valid(value)),
    created_at TEXT NOT NULL
               CHECK (created_at LIKE '____-__-__T__:__:__%'),
    updated_at TEXT NOT NULL
               CHECK (updated_at LIKE '____-__-__T__:__:__%')
               CHECK (updated_at >= created_at)
);

CREATE INDEX IF NOT EXISTS idx_kv_updated_at
    ON kv (updated_at);

-- ---------------------------------------------------------------------
-- Memory: task history               (sarix/memory.py: record_task)
-- pattern is the slot-normalised task ("file dhundho <slot>") that
-- routines() and suggest() group by. ok is 1/0 exactly as stored today.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS task_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task       TEXT NOT NULL
               CHECK (length(trim(task)) > 0),
    pattern    TEXT NOT NULL
               CHECK (length(trim(pattern)) > 0),
    ok         INTEGER NOT NULL
               CHECK (ok IN (0, 1)),
    summary    TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
               CHECK (created_at LIKE '____-__-__T__:__:__%')
);

-- routines(): WHERE ok = 1 GROUP BY pattern, plus latest-row lookup
-- per pattern (ORDER BY id DESC LIMIT 1) -- one index serves both.
CREATE INDEX IF NOT EXISTS idx_task_history_pattern_ok_id
    ON task_history (pattern, ok, id DESC);

-- suggest(): WHERE ok = 1 GROUP BY task.
CREATE INDEX IF NOT EXISTS idx_task_history_ok_task
    ON task_history (ok, task);

-- history(limit): most recent first is the rowid order; this index
-- serves time-window scans (e.g. "tasks since yesterday").
CREATE INDEX IF NOT EXISTS idx_task_history_created_at
    ON task_history (created_at);

-- ---------------------------------------------------------------------
-- Routines: promoted task patterns   (sarix/memory.py: routines())
-- A pattern becomes a routine after 3+ successful runs. The live,
-- always-correct derivation is the v_routines view below; this table
-- is the materialised/promoted form, so a routine can carry state the
-- derivation cannot (enabled on/off, first/last success) without
-- rewriting history. success_count >= 3 is the promotion rule itself.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS routines (
    pattern          TEXT PRIMARY KEY
                     CHECK (length(trim(pattern)) > 0),
    success_count    INTEGER NOT NULL
                     CHECK (success_count >= 3),
    failure_count    INTEGER NOT NULL DEFAULT 0
                     CHECK (failure_count >= 0),
    example_task     TEXT NOT NULL
                     CHECK (length(trim(example_task)) > 0),
    last_summary     TEXT NOT NULL DEFAULT '',
    last_task_id     INTEGER
                     REFERENCES task_history (id) ON DELETE SET NULL,
    first_success_at TEXT
                     CHECK (first_success_at IS NULL
                            OR first_success_at LIKE '____-__-__T__:__:__%'),
    last_success_at  TEXT
                     CHECK (last_success_at IS NULL
                            OR last_success_at LIKE '____-__-__T__:__:__%')
                     CHECK (last_success_at IS NULL
                            OR first_success_at IS NULL
                            OR last_success_at >= first_success_at),
    enabled          INTEGER NOT NULL DEFAULT 1
                     CHECK (enabled IN (0, 1)),
    created_at       TEXT NOT NULL
                     CHECK (created_at LIKE '____-__-__T__:__:__%'),
    updated_at       TEXT NOT NULL
                     CHECK (updated_at LIKE '____-__-__T__:__:__%')
                     CHECK (updated_at >= created_at)
);

CREATE INDEX IF NOT EXISTS idx_routines_enabled_count
    ON routines (enabled, success_count DESC, last_success_at DESC);

-- ---------------------------------------------------------------------
-- Audit: append-only hash chain      (sarix/audit.py: AuditLog)
-- One row per JSON-Lines entry {seq, ts, event, prev_hash, hash}:
--   event_json  <- event   (canonical JSON object, secrets pre-masked
--                           by the application, as audit.py does)
--   entry_hash  <- hash    sha256 over canonical JSON of
--                          {seq, ts, event, prev_hash}
-- Genesis prev_hash is 64 zeroes (audit.GENESIS_HASH). Hashes are
-- lowercase hex, exactly hashlib.sha256(...).hexdigest() output.
-- The triggers below enforce what audit.verify() checks: seq is the
-- 1-based position with no gaps, prev_hash links to the previous
-- entry, and history can never be updated or deleted in place.
-- Tamper-evidence, not tamper-proofing: whoever can rewrite the whole
-- database can recompute the chain (same limit as audit.py).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_entries (
    seq        INTEGER PRIMARY KEY
               CHECK (seq >= 1),
    ts         TEXT NOT NULL
               CHECK (ts LIKE '____-__-__T__:__:__%'),
    event_json TEXT NOT NULL
               CHECK (json_valid(event_json))
               CHECK (json_type(event_json) = 'object'),
    -- Convenience projection of event_json.$.event (every companion /
    -- core audit event carries an "event" name). NULL when absent.
    event_type TEXT GENERATED ALWAYS AS
               (json_extract(event_json, '$.event')) STORED,
    prev_hash  TEXT NOT NULL
               CHECK (length(prev_hash) = 64)
               CHECK (prev_hash NOT GLOB '*[^0-9a-f]*')
               CHECK (seq > 1
                      OR prev_hash =
                         '0000000000000000000000000000000000000000000000000000000000000000'),
    entry_hash TEXT NOT NULL UNIQUE
               CHECK (length(entry_hash) = 64)
               CHECK (entry_hash NOT GLOB '*[^0-9a-f]*')
);

CREATE INDEX IF NOT EXISTS idx_audit_event_type_seq
    ON audit_entries (event_type, seq);

CREATE INDEX IF NOT EXISTS idx_audit_ts
    ON audit_entries (ts);

-- Chain continuity on insert: next seq, prev_hash = current head
-- (or the genesis hash when the chain is empty).
CREATE TRIGGER IF NOT EXISTS trg_audit_chain_insert
BEFORE INSERT ON audit_entries
WHEN NEW.seq <> (SELECT COALESCE(MAX(seq), 0) + 1 FROM audit_entries)
  OR NEW.prev_hash <> COALESCE(
         (SELECT entry_hash FROM audit_entries ORDER BY seq DESC LIMIT 1),
         '0000000000000000000000000000000000000000000000000000000000000000')
BEGIN
    SELECT RAISE(ABORT,
        'audit chain: seq must be next position and prev_hash must link to head');
END;

-- Append-only: no in-place edits, no deletes. Archival/rotation is a
-- deliberate export-and-replace operation, never a quiet DELETE.
CREATE TRIGGER IF NOT EXISTS trg_audit_no_update
BEFORE UPDATE ON audit_entries
BEGIN
    SELECT RAISE(ABORT, 'audit_entries is append-only: UPDATE refused');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete
BEFORE DELETE ON audit_entries
BEGIN
    SELECT RAISE(ABORT, 'audit_entries is append-only: DELETE refused');
END;

-- ---------------------------------------------------------------------
-- Approvals: human decision queue    (sarix/companion.py: ApprovalQueue)
-- id is secrets.token_hex(8): 16 lowercase hex characters.
-- Lifecycle: pending -> approved | rejected | expired, decided once.
-- companion.py sets decided_at only for approved/rejected; an expired
-- item keeps decided_at NULL. TTL is 10..86400 seconds when present.
-- created_audit_seq / decided_audit_seq link the decision to the
-- audit chain, mirroring companion.py's fail-closed rule that an
-- approval must not live or be decided without its audit entry.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS approvals (
    id                TEXT PRIMARY KEY
                      CHECK (length(id) = 16)
                      CHECK (id NOT GLOB '*[^0-9a-f]*'),
    title             TEXT NOT NULL
                      CHECK (length(trim(title)) BETWEEN 1 AND 300),
    description       TEXT NOT NULL DEFAULT ''
                      CHECK (length(description) <= 2000),
    action_json       TEXT
                      CHECK (action_json IS NULL
                             OR (json_valid(action_json)
                                 AND json_type(action_json) = 'object')),
    tier              TEXT
                      CHECK (tier IS NULL
                             OR tier IN ('T0', 'T1', 'T2', 'T3', 'T4', 'T5')),
    status            TEXT NOT NULL DEFAULT 'pending'
                      CHECK (status IN
                             ('pending', 'approved', 'rejected', 'expired')),
    source            TEXT NOT NULL DEFAULT 'core'
                      CHECK (length(trim(source)) > 0),
    created_at        TEXT NOT NULL
                      CHECK (created_at LIKE '____-__-__T__:__:__%'),
    expires_at        TEXT
                      CHECK (expires_at IS NULL
                             OR expires_at LIKE '____-__-__T__:__:__%')
                      CHECK (expires_at IS NULL
                             OR CAST(strftime('%s', expires_at) AS INTEGER)
                                - CAST(strftime('%s', created_at) AS INTEGER)
                                BETWEEN 10 AND 86400),
    decided_at        TEXT
                      CHECK (decided_at IS NULL
                             OR decided_at LIKE '____-__-__T__:__:__%')
                      CHECK (decided_at IS NULL OR decided_at >= created_at),
    created_audit_seq INTEGER
                      REFERENCES audit_entries (seq) ON DELETE RESTRICT,
    decided_audit_seq INTEGER
                      REFERENCES audit_entries (seq) ON DELETE RESTRICT,
    -- Status/decided_at/audit-link consistency, as ApprovalQueue keeps it.
    CHECK ((status = 'pending'  AND decided_at IS NULL
                                 AND decided_audit_seq IS NULL)
        OR (status IN ('approved', 'rejected') AND decided_at IS NOT NULL)
        OR (status = 'expired'  AND decided_at IS NULL))
);

-- Expiry sweep + pending list: WHERE status = 'pending' ORDER BY created_at.
CREATE INDEX IF NOT EXISTS idx_approvals_status_created
    ON approvals (status, created_at);

CREATE INDEX IF NOT EXISTS idx_approvals_status_expires
    ON approvals (status, expires_at);

-- "Show me pending high-tier cards first" without scanning decided rows.
CREATE INDEX IF NOT EXISTS idx_approvals_pending_tier
    ON approvals (tier, created_at)
    WHERE status = 'pending';

-- Decide-once + immutability: a decided/expired approval can never be
-- changed again (companion.py answers 409), and the request itself
-- (title, action, tier, expiry, source) can never be edited under the
-- person deciding it. Only status / decided_at / decided_audit_seq
-- may move, and only out of 'pending'. Deleting decided rows (queue
-- pruning, as ApprovalQueue does when full) stays allowed.
CREATE TRIGGER IF NOT EXISTS trg_approvals_decide_once
BEFORE UPDATE ON approvals
WHEN OLD.status <> 'pending'
  OR NEW.id          IS NOT OLD.id
  OR NEW.title       IS NOT OLD.title
  OR NEW.description IS NOT OLD.description
  OR NEW.action_json IS NOT OLD.action_json
  OR NEW.tier        IS NOT OLD.tier
  OR NEW.source      IS NOT OLD.source
  OR NEW.created_at  IS NOT OLD.created_at
  OR NEW.expires_at  IS NOT OLD.expires_at
  OR NEW.created_audit_seq IS NOT OLD.created_audit_seq
BEGIN
    SELECT RAISE(ABORT,
        'approvals: decided once, request immutable (only pending may transition)');
END;

-- ---------------------------------------------------------------------
-- Views: the derivations the code already computes, kept in SQL so
-- every reader gets the same answer.
-- ---------------------------------------------------------------------

-- memory.routines(min_count=3): successful patterns, latest example.
DROP VIEW IF EXISTS v_routines;
CREATE VIEW v_routines AS
SELECT
    th.pattern        AS pattern,
    COUNT(*)          AS success_count,
    (SELECT t2.task FROM task_history AS t2
      WHERE t2.pattern = th.pattern AND t2.ok = 1
      ORDER BY t2.id DESC LIMIT 1)       AS example_task,
    (SELECT t2.summary FROM task_history AS t2
      WHERE t2.pattern = th.pattern AND t2.ok = 1
      ORDER BY t2.id DESC LIMIT 1)       AS last_summary,
    (SELECT t2.created_at FROM task_history AS t2
      WHERE t2.pattern = th.pattern AND t2.ok = 1
      ORDER BY t2.id DESC LIMIT 1)       AS last_at
FROM task_history AS th
WHERE th.ok = 1
GROUP BY th.pattern
HAVING COUNT(*) >= 3;

-- memory.stats(): {total, success, failed, success_rate}.
DROP VIEW IF EXISTS v_task_stats;
CREATE VIEW v_task_stats AS
SELECT
    COUNT(*)                                    AS total,
    COALESCE(SUM(ok), 0)                        AS success,
    COUNT(*) - COALESCE(SUM(ok), 0)             AS failed,
    CASE WHEN COUNT(*) = 0 THEN 0.0
         ELSE CAST(COALESCE(SUM(ok), 0) AS REAL) / COUNT(*)
    END                                         AS success_rate
FROM task_history;

-- companion pending cards, oldest first (ApprovalQueue.list order).
DROP VIEW IF EXISTS v_pending_approvals;
CREATE VIEW v_pending_approvals AS
SELECT id, title, description, action_json, tier, source,
       created_at, expires_at
FROM approvals
WHERE status = 'pending';

-- Current audit head: the row the next entry must link to.
DROP VIEW IF EXISTS v_audit_head;
CREATE VIEW v_audit_head AS
SELECT seq, ts, event_type, entry_hash
FROM audit_entries
ORDER BY seq DESC
LIMIT 1;

COMMIT;
