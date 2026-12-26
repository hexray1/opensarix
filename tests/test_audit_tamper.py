"""Audit-log tamper-detection tests (hash chain in sarix/audit.py).

The audit log is a SHA-256 hash chain: every entry hashes its own
contents together with the previous entry's hash.  These tests attack
a real log file the way a tamperer would -- editing, deleting,
inserting, duplicating, reordering and corrupting lines, flipping
single characters at random, and even recomputing hashes -- and pin
down exactly what ``verify()`` catches and where (``broken_at``).

Two honest limits of a self-contained hash chain are pinned as
documented behaviour, not hidden:

* truncating the *tail* (deleting the last line, or the whole file)
  leaves a shorter chain that still verifies -- detecting that needs
  an external anchor (see the sarix/audit.py docstring);
* an attacker who rewrites an entry *and* recomputes every hash from
  that point on also verifies, for the same reason.  Recomputing only
  the edited entry is caught at the next entry.

Randomised trials use a fixed seed, so every run attacks the log in
exactly the same ways and any failure reproduces bit-for-bit.

Standard library only.  Run from repo root:

    python3 -m unittest tests.test_audit_tamper -v
"""

import hashlib
import json
import os
import random
import stat
import string
import tempfile
import unittest
from pathlib import Path

from sarix.audit import AuditLog, GENESIS_HASH

SEED = 20261226

# Exact trial counts per randomised loop; each test asserts it really
# ran this many trials so the coverage cannot silently shrink.
RANDOM_TAMPER_TRIALS = 1000
SINGLE_CHAR_FLIP_TRIALS = 500
INTACT_CHAIN_EVENTS = 120

TOTAL_TRIALS = RANDOM_TAMPER_TRIALS + SINGLE_CHAR_FLIP_TRIALS

BASE_ENTRIES = 10


def _entry_hash(seq, ts, event, prev_hash):
    """Recompute an entry hash the way an informed attacker would."""
    payload = {"seq": seq, "ts": ts, "event": event, "prev_hash": prev_hash}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class _TamperBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "audit.jsonl"
        self.log = AuditLog(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def build_lines(self, count=BASE_ENTRIES):
        """A fresh intact log; returns its raw lines (no trailing \\n)."""
        if self.path.exists():
            self.path.unlink()
        for i in range(1, count + 1):
            self.log.append({"type": "step", "n": i, "amount": i * 10,
                             "note": f"entry number {i}"})
        return self.path.read_text(encoding="utf-8").splitlines()

    def verify_lines(self, lines):
        self.path.write_text(
            "".join(line + "\n" for line in lines), encoding="utf-8")
        return AuditLog(self.path).verify()

    def assert_broken_at(self, result, broken_at, count, context=""):
        self.assertFalse(result["ok"], f"{context} result={result!r}")
        self.assertEqual(result["broken_at"], broken_at,
                         f"{context} result={result!r}")
        self.assertEqual(result["count"], count,
                         f"{context} result={result!r}")


class TestTamperDetection(_TamperBase):
    def test_intact_log_verifies(self):
        lines = self.build_lines()
        self.assertEqual(self.verify_lines(lines),
                         {"ok": True, "count": BASE_ENTRIES,
                          "broken_at": None})

    def test_edit_event_at_every_position_detected(self):
        lines = self.build_lines()
        for pos in range(BASE_ENTRIES):
            forged = json.loads(lines[pos])
            forged["event"]["amount"] = 999999
            tampered = lines[:pos] + [json.dumps(forged)] + lines[pos + 1:]
            self.assert_broken_at(self.verify_lines(tampered), pos + 1,
                                  BASE_ENTRIES, f"edit event at {pos + 1}")

    def test_edit_each_field_detected(self):
        lines = self.build_lines()
        pos = 4  # a middle entry (seq 5)
        original = json.loads(lines[pos])
        mutations = {
            "ts": "2000-01-01T00:00:00+00:00",
            "seq": 999,
            "prev_hash": GENESIS_HASH,
            "hash": "f" * 64,
            "event": {"type": "step", "n": 5, "amount": 1,
                      "note": "rewritten"},
        }
        for field, value in mutations.items():
            with self.subTest(field=field):
                forged = dict(original)
                forged[field] = value
                tampered = lines[:pos] + [json.dumps(forged)] + lines[pos + 1:]
                self.assert_broken_at(self.verify_lines(tampered), pos + 1,
                                      BASE_ENTRIES, f"edit {field}")
        # Removing a field entirely is also caught at that entry.
        for field in ("seq", "ts", "event", "prev_hash", "hash"):
            with self.subTest(removed=field):
                forged = {k: v for k, v in original.items() if k != field}
                tampered = lines[:pos] + [json.dumps(forged)] + lines[pos + 1:]
                self.assert_broken_at(self.verify_lines(tampered), pos + 1,
                                      BASE_ENTRIES, f"remove {field}")

    def test_delete_non_last_line_detected_at_gap(self):
        lines = self.build_lines()
        for pos in range(BASE_ENTRIES - 1):
            tampered = lines[:pos] + lines[pos + 1:]
            self.assert_broken_at(self.verify_lines(tampered), pos + 1,
                                  BASE_ENTRIES - 1, f"delete line {pos + 1}")

    def test_insert_and_duplicate_lines_detected(self):
        lines = self.build_lines()
        # Garbage / forged JSON inserted anywhere breaks at that line.
        for pos in (0, 4, BASE_ENTRIES):
            forged = json.dumps({"seq": pos + 1, "ts": "x", "event": {},
                                 "prev_hash": GENESIS_HASH, "hash": "a" * 64})
            tampered = lines[:pos] + [forged] + lines[pos:]
            self.assert_broken_at(self.verify_lines(tampered), pos + 1,
                                  BASE_ENTRIES + 1, f"insert forged at {pos}")
            tampered = lines[:pos] + ["not json at all"] + lines[pos:]
            self.assert_broken_at(self.verify_lines(tampered), pos + 1,
                                  BASE_ENTRIES + 1, f"insert garbage at {pos}")
        # Duplicating a line: the copy itself links correctly, the
        # original after it no longer fits the sequence.
        for pos in (0, 4, BASE_ENTRIES - 2):
            tampered = lines[:pos + 1] + [lines[pos]] + lines[pos + 1:]
            self.assert_broken_at(self.verify_lines(tampered), pos + 2,
                                  BASE_ENTRIES + 1, f"duplicate line {pos + 1}")

    def test_reorder_detected(self):
        lines = self.build_lines()
        for pos in range(BASE_ENTRIES - 1):
            tampered = list(lines)
            tampered[pos], tampered[pos + 1] = tampered[pos + 1], tampered[pos]
            self.assert_broken_at(self.verify_lines(tampered), pos + 1,
                                  BASE_ENTRIES, f"swap {pos + 1}/{pos + 2}")
        self.assert_broken_at(self.verify_lines(lines[::-1]), 1,
                              BASE_ENTRIES, "reversed log")

    def test_corrupt_line_detected(self):
        lines = self.build_lines()
        for pos in (0, 4, BASE_ENTRIES - 1):
            for junk in ("", "{}", "[]", "null", "42", '{"seq": 1}',
                         lines[pos][:len(lines[pos]) // 2]):
                if junk == "":
                    continue  # blank lines are ignored by design (below)
                tampered = lines[:pos] + [junk] + lines[pos + 1:]
                self.assert_broken_at(self.verify_lines(tampered), pos + 1,
                                      BASE_ENTRIES, f"corrupt {pos + 1}: {junk!r}")

    def test_append_refuses_tampered_chain_and_leaves_file_untouched(self):
        lines = self.build_lines()
        forged = json.loads(lines[2])
        forged["event"]["amount"] = 0
        tampered = lines[:2] + [json.dumps(forged)] + lines[3:]
        self.path.write_text("".join(line + "\n" for line in tampered),
                             encoding="utf-8")
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            AuditLog(self.path).append({"type": "cover-up"})
        self.assertEqual(self.path.read_bytes(), before)

    def test_recomputed_single_entry_caught_at_next_entry(self):
        lines = self.build_lines()
        pos = 4
        forged = json.loads(lines[pos])
        forged["event"]["amount"] = 999999
        forged["hash"] = _entry_hash(forged["seq"], forged["ts"],
                                     forged["event"], forged["prev_hash"])
        tampered = lines[:pos] + [json.dumps(forged)] + lines[pos + 1:]
        # The forged entry now hashes correctly, but the next entry
        # still points at the original hash.
        self.assert_broken_at(self.verify_lines(tampered), pos + 2,
                              BASE_ENTRIES, "recomputed single entry")

    def test_documented_limits_tail_truncation_and_full_rewrite(self):
        """Pin the known limits: these need an external anchor.

        If a future version adds anchoring, these assertions should be
        flipped deliberately -- not silently.
        """
        lines = self.build_lines()
        # Deleting only the last line leaves a valid shorter chain.
        self.assertEqual(self.verify_lines(lines[:-1]),
                         {"ok": True, "count": BASE_ENTRIES - 1,
                          "broken_at": None})
        # Deleting everything looks like a fresh, empty log.
        self.assertEqual(self.verify_lines([]),
                         {"ok": True, "count": 0, "broken_at": None})
        # Rewriting history AND recomputing every hash from the edit
        # onward produces a self-consistent chain.
        entries = [json.loads(line) for line in lines]
        entries[4]["event"]["amount"] = 999999
        prev = entries[3]["hash"]
        for entry in entries[4:]:
            entry["prev_hash"] = prev
            entry["hash"] = _entry_hash(entry["seq"], entry["ts"],
                                        entry["event"], prev)
            prev = entry["hash"]
        rewritten = [json.dumps(entry) for entry in entries]
        self.assertEqual(self.verify_lines(rewritten),
                         {"ok": True, "count": BASE_ENTRIES,
                          "broken_at": None})

    def test_blank_lines_ignored_and_empty_file_is_valid(self):
        lines = self.build_lines(3)
        with_blanks = [lines[0], "", "   ", lines[1], lines[2], ""]
        self.assertEqual(self.verify_lines(with_blanks),
                         {"ok": True, "count": 3, "broken_at": None})
        self.path.write_text("", encoding="utf-8")
        self.assertEqual(AuditLog(self.path).verify(),
                         {"ok": True, "count": 0, "broken_at": None})
        self.path.unlink()
        self.assertEqual(AuditLog(self.path).verify(),
                         {"ok": True, "count": 0, "broken_at": None})


class TestRandomTamperFuzz(_TamperBase):
    def test_fuzz_random_tamper_always_detected(self):
        rng = random.Random(SEED)
        lines = self.build_lines()
        ran = 0
        for trial in range(RANDOM_TAMPER_TRIALS):
            kind = rng.choice(("edit_event", "edit_hash", "edit_prev",
                               "edit_ts", "edit_seq", "delete", "swap",
                               "insert_garbage", "insert_forged",
                               "duplicate", "corrupt"))
            # delete/swap/duplicate need a non-last position to be
            # detectable (tail truncation is the documented limit).
            if kind in ("delete", "swap", "duplicate"):
                pos = rng.randrange(BASE_ENTRIES - 1)
            else:
                pos = rng.randrange(BASE_ENTRIES)
            tampered = list(lines)
            if kind == "edit_event":
                entry = json.loads(tampered[pos])
                entry["event"]["amount"] = rng.randrange(10 ** 6)
                entry["event"]["note"] = "tampered"
                tampered[pos] = json.dumps(entry)
            elif kind == "edit_hash":
                entry = json.loads(tampered[pos])
                entry["hash"] = "".join(
                    rng.choice("0123456789abcdef") for _ in range(64))
                tampered[pos] = json.dumps(entry)
            elif kind == "edit_prev":
                entry = json.loads(tampered[pos])
                entry["prev_hash"] = "".join(
                    rng.choice("0123456789abcdef") for _ in range(64))
                tampered[pos] = json.dumps(entry)
            elif kind == "edit_ts":
                entry = json.loads(tampered[pos])
                entry["ts"] = "1999-12-31T23:59:59+00:00"
                tampered[pos] = json.dumps(entry)
            elif kind == "edit_seq":
                entry = json.loads(tampered[pos])
                entry["seq"] = pos + rng.choice((2, 100, -1)) + 1
                tampered[pos] = json.dumps(entry)
            elif kind == "delete":
                del tampered[pos]
            elif kind == "swap":
                tampered[pos], tampered[pos + 1] = (
                    tampered[pos + 1], tampered[pos])
            elif kind == "insert_garbage":
                tampered.insert(pos, rng.choice(
                    ("garbage", "{broken", "[]", "null")))
            elif kind == "insert_forged":
                tampered.insert(pos, json.dumps(
                    {"seq": pos + 1, "ts": "x", "event": {"n": pos},
                     "prev_hash": GENESIS_HASH, "hash": "b" * 64}))
            elif kind == "duplicate":
                tampered.insert(pos + 1, tampered[pos])
            else:  # corrupt
                tampered[pos] = tampered[pos][:rng.randrange(
                    1, len(tampered[pos]))]
            result = self.verify_lines(tampered)
            context = (f"seed={SEED} trial={trial} kind={kind} pos={pos} "
                       f"result={result!r}")
            self.assertFalse(result["ok"], context)
            self.assertIsNotNone(result["broken_at"], context)
            # The break surfaces at the tamper point, or at most one
            # entry later (the duplicate-line case).
            self.assertLessEqual(result["broken_at"], pos + 2, context)
            ran += 1
        self.assertEqual(ran, RANDOM_TAMPER_TRIALS)

    def test_fuzz_single_character_flip_always_detected(self):
        rng = random.Random(SEED + 1)
        lines = self.build_lines()
        replacements = string.ascii_letters + string.digits + "{}[]\":,._-"
        ran = 0
        for trial in range(SINGLE_CHAR_FLIP_TRIALS):
            pos = rng.randrange(BASE_ENTRIES)
            line = lines[pos]
            index = rng.randrange(len(line))
            replacement = rng.choice(
                [c for c in replacements if c != line[index]])
            flipped = line[:index] + replacement + line[index + 1:]
            tampered = lines[:pos] + [flipped] + lines[pos + 1:]
            result = self.verify_lines(tampered)
            context = (f"seed={SEED + 1} trial={trial} pos={pos} "
                       f"index={index} {line[index]!r}->{replacement!r} "
                       f"result={result!r}")
            self.assertFalse(result["ok"], context)
            self.assertEqual(result["broken_at"], pos + 1, context)
            ran += 1
        self.assertEqual(ran, SINGLE_CHAR_FLIP_TRIALS)


class TestIntactChainFuzz(_TamperBase):
    def test_fuzz_random_events_chain_and_round_trip(self):
        rng = random.Random(SEED + 2)
        words = ("report", "file", "dhundho", "काम", "done", "step",
                 "owner", "draft", "check", "ok")
        events = []
        for i in range(INTACT_CHAIN_EVENTS):
            events.append({
                "type": rng.choice(("task", "step", "decision")),
                "n": i,
                "ok": rng.random() < 0.5,
                "amount": rng.choice((0, 1, 250, 99999)),
                "note": " ".join(rng.choice(words)
                                 for _ in range(rng.randrange(1, 5))),
                "tags": [rng.choice(words) for _ in range(rng.randrange(3))],
                "meta": {"depth": rng.randrange(5), "ref": None},
            })
        entries = [self.log.append(event) for event in events]
        self.assertEqual(self.log.verify(),
                         {"ok": True, "count": INTACT_CHAIN_EVENTS,
                          "broken_at": None})
        self.assertEqual(entries[0]["prev_hash"], GENESIS_HASH)
        for previous, current in zip(entries, entries[1:]):
            self.assertEqual(current["prev_hash"], previous["hash"])
            self.assertEqual(current["seq"], previous["seq"] + 1)
        stored = AuditLog(self.path).entries()
        self.assertEqual([entry["event"] for entry in stored], events)
        # The chain continues correctly from a fresh instance.
        extra = AuditLog(self.path).append({"type": "after-restart"})
        self.assertEqual(extra["seq"], INTACT_CHAIN_EVENTS + 1)
        self.assertTrue(AuditLog(self.path).verify()["ok"])

    def test_secrets_masked_in_nested_events_before_writing(self):
        secret = "sk-abcdef1234567890XYZ"
        self.log.append({"note": f"used api_key={secret}",
                         "nested": {"items": [f"password: {secret}"]}})
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("abcdef1234567890XYZ", raw)
        self.assertIn("REDACTED", raw)
        self.assertTrue(self.log.verify()["ok"])

    def test_non_dict_events_rejected(self):
        for bad in ("text", 42, None, ["event"], ("event",), True):
            with self.subTest(bad=repr(bad)):
                with self.assertRaises(TypeError):
                    self.log.append(bad)
        self.assertEqual(self.log.verify()["count"], 0)

    @unittest.skipUnless(os.name == "posix", "POSIX permissions only")
    def test_append_forces_0600_even_on_preexisting_loose_file(self):
        self.path.write_text("", encoding="utf-8")
        os.chmod(self.path, 0o644)
        self.log.append({"n": 1})
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
