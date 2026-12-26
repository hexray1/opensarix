"""OpenSarix SQL schema tests: sql/schema.sql applied via sqlite3.

Stdlib only, offline, in-memory database. The schema is the canonical
design for memory (kv / task_history / routines), the audit hash chain
and companion approvals; these tests verify the tables, indexes,
constraints, triggers and views actually behave as designed -- not
just that the file parses.
"""

import hashlib
import json
import sqlite3
import unittest
from pathlib import Path

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "sql" / "schema.sql"
GENESIS = "0" * 64
TS = "2026-12-26T04:40:52+00:00"
TS2 = "2026-12-26T05:40:52+00:00"  # TS + 3600s


def entry_hash(seq, ts, event, prev_hash):
    """Same hash audit.py computes: sha256 of canonical JSON."""
    payload = {"seq": seq, "ts": ts, "event": event, "prev_hash": prev_hash}
    canonical = json.dumps(payload, sort_keys=True,
                           separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class SchemaTestCase(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        self.conn.executescript(self.schema_sql)

    def tearDown(self):
        self.conn.close()

    def names(self, kind):
        rows = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = ? "
            "AND name NOT LIKE 'sqlite_%'", (kind,)).fetchall()
        return {row["name"] for row in rows}

    def insert_audit(self, seq, event, prev_hash, ts=TS):
        digest = entry_hash(seq, ts, event, prev_hash)
        self.conn.execute(
            "INSERT INTO audit_entries (seq, ts, event_json, prev_hash, entry_hash)"
            " VALUES (?, ?, ?, ?, ?)",
            (seq, ts, json.dumps(event, sort_keys=True), prev_hash, digest))
        return digest

    def insert_approval(self, approval_id="0123456789abcdef", **overrides):
        row = {
            "id": approval_id, "title": "Mail bheju?", "description": "",
            "action_json": '{"kind": "mail_send"}', "tier": "T3",
            "status": "pending", "source": "core",
            "created_at": TS, "expires_at": TS2, "decided_at": None,
            "created_audit_seq": None, "decided_audit_seq": None,
        }
        row.update(overrides)
        self.conn.execute(
            "INSERT INTO approvals (id, title, description, action_json, tier,"
            " status, source, created_at, expires_at, decided_at,"
            " created_audit_seq, decided_audit_seq)"
            " VALUES (:id, :title, :description, :action_json, :tier, :status,"
            " :source, :created_at, :expires_at, :decided_at,"
            " :created_audit_seq, :decided_audit_seq)", row)


class TestSchemaShape(SchemaTestCase):
    def test_tables_views_indexes_triggers_exist(self):
        self.assertEqual(self.names("table"), {
            "schema_meta", "kv", "task_history", "routines",
            "audit_entries", "approvals"})
        self.assertEqual(self.names("view"), {
            "v_routines", "v_task_stats", "v_pending_approvals", "v_audit_head"})
        self.assertTrue({
            "idx_kv_updated_at",
            "idx_task_history_pattern_ok_id",
            "idx_task_history_ok_task",
            "idx_task_history_created_at",
            "idx_routines_enabled_count",
            "idx_audit_event_type_seq",
            "idx_audit_ts",
            "idx_approvals_status_created",
            "idx_approvals_status_expires",
            "idx_approvals_pending_tier",
        }.issubset(self.names("index")))
        self.assertEqual(self.names("trigger"), {
            "trg_audit_chain_insert", "trg_audit_no_update",
            "trg_audit_no_delete", "trg_approvals_decide_once"})

    def test_applying_twice_is_idempotent_and_versioned(self):
        self.conn.executescript(self.schema_sql)  # second apply: no error
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(version, 1)
        meta = dict(self.conn.execute(
            "SELECT key, value FROM schema_meta").fetchall())
        self.assertEqual(meta, {"schema_name": "opensarix",
                                "schema_version": "1"})

    def test_foreign_keys_enforced_on_this_connection(self):
        self.assertEqual(
            self.conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_approval(created_audit_seq=999)  # no such audit row


class TestKv(SchemaTestCase):
    def test_insert_and_upsert_like_memory_remember(self):
        self.conn.execute(
            "INSERT INTO kv VALUES ('city', '\"Chirang\"', ?, ?)", (TS, TS))
        self.conn.execute(
            "INSERT INTO kv (key, value, created_at, updated_at)"
            " VALUES ('city', '\"Assam\"', ?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value,"
            " updated_at = excluded.updated_at", (TS2, TS2))
        row = self.conn.execute(
            "SELECT value, created_at, updated_at FROM kv WHERE key = 'city'"
        ).fetchone()
        self.assertEqual(json.loads(row["value"]), "Assam")
        self.assertEqual(row["created_at"], TS)       # preserved on upsert
        self.assertEqual(row["updated_at"], TS2)

    def test_non_json_value_and_empty_key_rejected(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO kv VALUES ('bad', 'not json', ?, ?)", (TS, TS))
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO kv VALUES ('  ', '1', ?, ?)", (TS, TS))

    def test_secret_looking_keys_refused_like_memory_py(self):
        for key in ("password", "user_password", "api_key", "API-KEY",
                    "apiKey", "auth_token", "my_secret", "private_key",
                    "db_credential", "passwd"):
            with self.subTest(key=key):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.conn.execute(
                        "INSERT INTO kv VALUES (?, '\"x\"', ?, ?)", (key, TS, TS))


class TestTaskHistoryAndRoutines(SchemaTestCase):
    def record(self, task, pattern, ok, summary=""):
        return self.conn.execute(
            "INSERT INTO task_history (task, pattern, ok, summary, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (task, pattern, ok, summary, TS)).lastrowid

    def test_ok_must_be_zero_or_one(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.record("kaam", "kaam", 2)

    def test_routines_view_needs_three_successes(self):
        for name in ("report.pdf", "invoice.pdf", "notes.pdf"):
            self.record(f"file dhundho {name}", "file dhundho <slot>", 1, "mila")
        self.record("file dhundho gayab.pdf", "file dhundho <slot>", 0)
        self.record("mail bhejo", "mail bhejo", 1)
        self.record("mail bhejo", "mail bhejo", 1)  # only 2: not a routine
        rows = self.conn.execute("SELECT * FROM v_routines").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["pattern"], "file dhundho <slot>")
        self.assertEqual(rows[0]["success_count"], 3)
        self.assertEqual(rows[0]["example_task"], "file dhundho notes.pdf")
        self.assertEqual(rows[0]["last_summary"], "mila")

    def test_task_stats_view(self):
        self.record("a", "a", 1)
        self.record("b", "b", 1)
        self.record("c", "c", 0)
        row = self.conn.execute("SELECT * FROM v_task_stats").fetchone()
        self.assertEqual((row["total"], row["success"], row["failed"]), (3, 2, 1))
        self.assertAlmostEqual(row["success_rate"], 2 / 3)

    def test_promoted_routine_table_rules(self):
        task_id = self.record("file dhundho report.pdf",
                              "file dhundho <slot>", 1)
        self.conn.execute(
            "INSERT INTO routines (pattern, success_count, example_task,"
            " last_task_id, first_success_at, last_success_at,"
            " created_at, updated_at) VALUES (?, 3, ?, ?, ?, ?, ?, ?)",
            ("file dhundho <slot>", "file dhundho report.pdf", task_id,
             TS, TS, TS, TS))
        row = self.conn.execute(
            "SELECT enabled, failure_count FROM routines").fetchone()
        self.assertEqual((row["enabled"], row["failure_count"]), (1, 0))
        # Below the 3-success promotion rule: refused.
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO routines (pattern, success_count, example_task,"
                " created_at, updated_at) VALUES ('naya', 2, 'naya', ?, ?)",
                (TS, TS))
        # Deleting the referenced history row nulls the link, routine stays.
        self.conn.execute("DELETE FROM task_history WHERE id = ?", (task_id,))
        self.assertIsNone(self.conn.execute(
            "SELECT last_task_id FROM routines").fetchone()[0])

    def test_pattern_lookup_uses_index(self):
        plan = self.conn.execute(
            "EXPLAIN QUERY PLAN SELECT * FROM task_history"
            " WHERE pattern = 'x' AND ok = 1 ORDER BY id DESC").fetchall()
        self.assertTrue(any("idx_task_history_pattern_ok_id" in row["detail"]
                            for row in plan), [row["detail"] for row in plan])


class TestAuditChain(SchemaTestCase):
    def test_genesis_and_linked_second_entry(self):
        head = self.insert_audit(1, {"event": "boot"}, GENESIS)
        head2 = self.insert_audit(2, {"event": "companion_approval_created",
                                      "approval_id": "0123456789abcdef"}, head)
        row = self.conn.execute("SELECT * FROM v_audit_head").fetchone()
        self.assertEqual(row["seq"], 2)
        self.assertEqual(row["entry_hash"], head2)
        self.assertEqual(row["event_type"], "companion_approval_created")

    def test_wrong_prev_hash_or_seq_gap_refused(self):
        head = self.insert_audit(1, {"event": "boot"}, GENESIS)
        with self.assertRaises(sqlite3.IntegrityError):  # prev not the head
            self.insert_audit(2, {"event": "x"}, GENESIS)
        with self.assertRaises(sqlite3.IntegrityError):  # seq gap
            self.insert_audit(3, {"event": "x"}, head)

    def test_first_entry_must_link_to_genesis(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_audit(1, {"event": "boot"}, "a" * 64)

    def test_append_only_no_update_no_delete(self):
        self.insert_audit(1, {"event": "boot"}, GENESIS)
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "UPDATE audit_entries SET event_json = '{}' WHERE seq = 1")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("DELETE FROM audit_entries WHERE seq = 1")

    def test_event_must_be_json_object_and_hash_lowercase_hex(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO audit_entries VALUES (1, ?, '[1,2]', ?, ?)",
                (TS, GENESIS, "b" * 64))
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO audit_entries VALUES (1, ?, '{}', ?, ?)",
                (TS, GENESIS, "B" * 64))  # uppercase: not hexdigest output


class TestApprovals(SchemaTestCase):
    def test_pending_then_approved_once(self):
        audit_seq_hash = self.insert_audit(
            1, {"event": "companion_approval_created"}, GENESIS)
        self.insert_approval(created_audit_seq=1)
        self.insert_audit(2, {"event": "companion_approval_decided"},
                          audit_seq_hash, ts=TS2)
        self.conn.execute(
            "UPDATE approvals SET status = 'approved', decided_at = ?,"
            " decided_audit_seq = 2 WHERE id = '0123456789abcdef'", (TS2,))
        row = self.conn.execute("SELECT status, decided_at FROM approvals").fetchone()
        self.assertEqual((row["status"], row["decided_at"]), ("approved", TS2))
        # Second decision: refused, like companion.py's 409.
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "UPDATE approvals SET status = 'rejected', decided_at = ?"
                " WHERE id = '0123456789abcdef'", (TS2,))

    def test_request_immutable_while_pending(self):
        self.insert_approval()
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "UPDATE approvals SET title = 'badla hua title'"
                " WHERE id = '0123456789abcdef'")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "UPDATE approvals SET tier = 'T0'"
                " WHERE id = '0123456789abcdef'")

    def test_expire_transition_keeps_decided_at_null(self):
        self.insert_approval()
        self.conn.execute(
            "UPDATE approvals SET status = 'expired'"
            " WHERE id = '0123456789abcdef'")
        row = self.conn.execute(
            "SELECT status, decided_at FROM approvals").fetchone()
        self.assertEqual((row["status"], row["decided_at"]), ("expired", None))
        # But an expired row inserted with decided_at is inconsistent.
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_approval("aaaaaaaaaaaaaaaa", status="expired",
                                 decided_at=TS2)

    def test_pending_view_and_validation_rules(self):
        self.insert_approval()
        self.insert_approval("bbbbbbbbbbbbbbbb", title="Doosra kaam")
        self.conn.execute(
            "UPDATE approvals SET status = 'rejected', decided_at = ?"
            " WHERE id = 'bbbbbbbbbbbbbbbb'", (TS2,))
        pending = self.conn.execute(
            "SELECT id FROM v_pending_approvals").fetchall()
        self.assertEqual([row["id"] for row in pending], ["0123456789abcdef"])

        bad_rows = [
            {"tier": "T9"},                                  # tier T0..T5 only
            {"status": "maybe"},                             # unknown status
            {"title": "x" * 301},                            # title max 300
            {"description": "x" * 2001},                     # description max 2000
            {"expires_at": TS},                              # TTL below 10s
            {"expires_at": "2026-12-28T04:40:52+00:00"},     # TTL above 86400s
            {"action_json": '"not an object"'},              # action must be dict
            {"decided_at": TS2},                             # pending + decided_at
        ]
        for index, overrides in enumerate(bad_rows):
            with self.subTest(overrides=list(overrides)):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_approval(f"{index:016x}", **overrides)
        with self.assertRaises(sqlite3.IntegrityError):      # id: token_hex(8)
            self.insert_approval("not-hex-id!!")


if __name__ == "__main__":
    unittest.main()
