"""Lane 7 tests: policy tiers, audit hash chain, kill switch, masking.

Run from repo root:  python3 -m unittest discover -s tests -v
"""

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from sarix.audit import AuditLog
from sarix.killswitch import KillSwitch
from sarix.policy import PolicyEngine, mask_secrets


def action(kind, **params):
    return {"kind": kind, "params": params, "description": f"test {kind}"}


class TestPolicyTiers(unittest.TestCase):
    def setUp(self):
        self.engine = PolicyEngine()

    def test_t0_read_kinds_auto_allowed(self):
        for kind in ("file_read", "file_find", "file_list", "web_fetch",
                     "web_extract", "read", "find", "list", "fetch",
                     "stop", "noop"):
            with self.subTest(kind=kind):
                d = self.engine.decide(action(kind))
                self.assertEqual(d["tier"], "T0")
                self.assertTrue(d["allowed"])
                self.assertFalse(d["needs_approval"])

    def test_t1_reversible_write_auto_allowed(self):
        for kind in ("file_write", "file_rename", "mail_draft",
                     "write", "rename", "draft"):
            with self.subTest(kind=kind):
                d = self.engine.decide(action(kind))
                self.assertEqual(d["tier"], "T1")
                self.assertTrue(d["allowed"])
                self.assertFalse(d["needs_approval"])

    def test_t2_send_needs_approval(self):
        for kind in ("mail_send", "message"):
            with self.subTest(kind=kind):
                d = self.engine.decide(action(kind))
                self.assertEqual(d["tier"], "T2")
                self.assertFalse(d["allowed"])
                self.assertTrue(d["needs_approval"])

    def test_t3_delete_needs_approval(self):
        d = self.engine.decide(action("file_delete", path="old.txt"))
        self.assertEqual(d["tier"], "T3")
        self.assertFalse(d["allowed"])
        self.assertTrue(d["needs_approval"])

    def test_t4_pay_never_auto_allowed(self):
        for kind in ("pay", "payment"):
            with self.subTest(kind=kind):
                d = self.engine.decide(action(kind, amount=100))
                self.assertEqual(d["tier"], "T4")
                self.assertFalse(d["allowed"])
                self.assertTrue(d["needs_approval"])

    def test_t4_pay_ignores_approved_flag_in_params(self):
        # decide() must never grant payment approval itself, even if the
        # action claims a human already approved it.
        d = self.engine.decide(action("pay", amount=1, approved=True,
                                      approval="yes", human_approved=True))
        self.assertFalse(d["allowed"])
        self.assertTrue(d["needs_approval"])
        self.assertEqual(d["tier"], "T4")

    def test_t5_blocked_no_approval_unlocks(self):
        for kind in ("secret_read", "audit_delete", "policy_change"):
            with self.subTest(kind=kind):
                d = self.engine.decide(action(kind))
                self.assertEqual(d["tier"], "T5")
                self.assertFalse(d["allowed"])
                self.assertFalse(d["needs_approval"])

    def test_unknown_kind_fail_closed(self):
        d = self.engine.decide(action("launch_missiles"))
        self.assertFalse(d["allowed"])
        self.assertTrue(d["needs_approval"])

    def test_malformed_action_fail_closed(self):
        for bad in (None, "pay", 42, {}, {"kind": ""}, {"kind": None},
                    {"params": {}}):
            with self.subTest(bad=repr(bad)):
                d = self.engine.decide(bad)
                self.assertFalse(d["allowed"])
                self.assertTrue(d["needs_approval"])

    def test_decision_shape_and_reason(self):
        d = self.engine.decide(action("file_read", path="a.txt"))
        self.assertEqual(set(d), {"allowed", "tier", "needs_approval", "reason"})
        self.assertIsInstance(d["reason"], str)
        self.assertTrue(d["reason"])

    def test_reading_secret_file_is_t5_blocked(self):
        for path in (".env", "config/.env.production", "~/.ssh/id_rsa",
                     "certs/server.pem", "credentials.json"):
            with self.subTest(path=path):
                d = self.engine.decide(action("file_read", path=path))
                self.assertEqual(d["tier"], "T5")
                self.assertFalse(d["allowed"])
                self.assertFalse(d["needs_approval"])

    def test_deleting_audit_log_is_t5_blocked(self):
        d = self.engine.decide(action("file_delete", path="logs/audit.log"))
        self.assertEqual(d["tier"], "T5")
        self.assertFalse(d["allowed"])

    def test_ordinary_file_read_still_t0(self):
        d = self.engine.decide(action("file_read", path="secret-recipe.txt"))
        self.assertEqual(d["tier"], "T0")
        self.assertTrue(d["allowed"])


class TestMaskSecrets(unittest.TestCase):
    def test_labelled_api_key_and_password_masked(self):
        out = mask_secrets("api_key=sk-abcdef1234567890 password: hunter2")
        self.assertNotIn("abcdef1234567890", out)
        self.assertNotIn("hunter2", out)
        self.assertIn("api_key=", out)  # label kept, value hidden

    def test_known_token_shapes_masked(self):
        samples = [
            "key sk-proj-1234567890abcdefghij end",
            "aws AKIAIOSFODNN7EXAMPLE end",
            "gh ghp_1234567890abcdefghijklmnopqrstuv end",
            "stripe sk_live_1234567890abcdefghij end",
            "Authorization: Bearer abcdef1234567890",
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                out = mask_secrets(sample)
                self.assertIn("REDACTED", out)
                for token in sample.split():
                    if len(token) > 12 and token not in ("Authorization:",):
                        self.assertNotIn(token, out)

    def test_plain_text_unchanged_and_none_safe(self):
        self.assertEqual(mask_secrets("report file dhundho please"),
                         "report file dhundho please")
        self.assertEqual(mask_secrets(""), "")
        self.assertEqual(mask_secrets(None), "")


class TestAuditLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "audit.jsonl"
        self.log = AuditLog(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_append_and_verify_chain(self):
        e1 = self.log.append({"type": "task", "task": "find report"})
        e2 = self.log.append({"type": "step", "kind": "file_find", "ok": True})
        self.assertEqual(e1["seq"], 1)
        self.assertEqual(e1["prev_hash"], "0" * 64)
        self.assertEqual(e2["prev_hash"], e1["hash"])
        self.assertEqual(len(e1["hash"]), 64)
        result = self.log.verify()
        self.assertEqual(result, {"ok": True, "count": 2, "broken_at": None})

    def test_verify_empty_and_missing_log(self):
        self.assertEqual(self.log.verify(),
                         {"ok": True, "count": 0, "broken_at": None})

    def test_chain_continues_across_instances(self):
        self.log.append({"n": 1})
        other = AuditLog(self.path)  # e.g. a restarted process
        entry = other.append({"n": 2})
        self.assertEqual(entry["seq"], 2)
        self.assertTrue(other.verify()["ok"])

    def test_tampered_entry_detected(self):
        self.log.append({"type": "pay", "amount": 10})
        self.log.append({"type": "pay", "amount": 20})
        self.log.append({"type": "done"})
        lines = self.path.read_text(encoding="utf-8").splitlines()
        forged = json.loads(lines[1])
        forged["event"]["amount"] = 999999  # rewrite history
        lines[1] = json.dumps(forged)
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = self.log.verify()
        self.assertFalse(result["ok"])
        self.assertEqual(result["broken_at"], 2)
        self.assertEqual(result["count"], 3)

    def test_deleted_line_detected(self):
        for i in range(3):
            self.log.append({"n": i})
        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.path.write_text("\n".join([lines[0], lines[2]]) + "\n",
                             encoding="utf-8")
        result = self.log.verify()
        self.assertFalse(result["ok"])
        self.assertEqual(result["broken_at"], 2)

    def test_append_refuses_to_extend_broken_chain(self):
        self.log.append({"n": 1})
        self.path.write_text('{"seq": 1, "forged": true}\n', encoding="utf-8")
        with self.assertRaises(ValueError):
            self.log.append({"n": 2})

    def test_file_permission_600(self):
        self.log.append({"n": 1})
        mode = stat.S_IMODE(os.stat(self.path).st_mode)
        self.assertEqual(mode, 0o600)

    def test_secrets_masked_before_writing(self):
        self.log.append({"note": "used api_key=sk-abcdef1234567890 ok"})
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("abcdef1234567890", raw)
        self.assertTrue(self.log.verify()["ok"])

    def test_non_dict_event_rejected(self):
        with self.assertRaises(TypeError):
            self.log.append("not a dict")


class TestKillSwitch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "KILLSWITCH"
        self.switch = KillSwitch(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_trip_and_reset(self):
        self.assertFalse(self.switch.tripped())
        self.assertTrue(self.switch.trip("user said stop"))
        self.assertTrue(self.switch.tripped())
        self.assertEqual(self.switch.reason(), "user said stop")
        self.assertFalse(self.switch.reset())
        self.assertFalse(self.switch.tripped())

    def test_visible_to_other_instance_and_plain_touch(self):
        # Another process sees the trip...
        self.switch.trip()
        self.assertTrue(KillSwitch(self.path).tripped())
        self.switch.reset()
        # ...and a bare `touch` (empty file) also stops Sarix.
        self.path.touch()
        self.assertTrue(self.switch.tripped())
        self.assertEqual(self.switch.reason(), "")

    def test_reset_idempotent_and_corrupt_file_trips(self):
        self.assertFalse(self.switch.reset())  # already clear: no error
        self.path.write_text("not json at all", encoding="utf-8")
        self.assertTrue(self.switch.tripped())  # fail closed
        self.switch.reset()
        self.assertFalse(self.switch.tripped())


if __name__ == "__main__":
    unittest.main()
