"""Lane 9 tests: sarix.memory (unittest, stdlib only, offline)."""

import os
import stat
import tempfile
import unittest

from sarix.memory import Memory, SecretRefusedError


class MemoryTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "sarix-memory.db")
        self.mem = Memory(self.db_path)

    def tearDown(self):
        self.mem.close()
        self._tmp.cleanup()


class TestKeyValue(MemoryTestCase):
    def test_remember_and_recall_json_values(self):
        self.assertTrue(self.mem.remember("user_name", "Sir"))
        self.assertTrue(self.mem.remember("prefs", {"lang": "hinglish", "n": 3}))
        self.assertTrue(self.mem.remember("tags", ["a", "b"]))
        self.assertEqual(self.mem.recall("user_name"), "Sir")
        self.assertEqual(self.mem.recall("prefs"), {"lang": "hinglish", "n": 3})
        self.assertEqual(self.mem.recall("tags"), ["a", "b"])

    def test_recall_missing_returns_none_and_default(self):
        self.assertIsNone(self.mem.recall("nahi_hai"))
        self.assertEqual(self.mem.recall("nahi_hai", "fallback"), "fallback")

    def test_remember_overwrites_existing_key(self):
        self.mem.remember("city", "Chirang")
        self.mem.remember("city", "Assam")
        self.assertEqual(self.mem.recall("city"), "Assam")
        self.assertEqual(self.mem.keys(), ["city"])

    def test_forget_removes_key(self):
        self.mem.remember("temp", 123)
        self.assertTrue(self.mem.forget("temp"))
        self.assertIsNone(self.mem.recall("temp"))
        self.assertFalse(self.mem.forget("temp"))  # already gone

    def test_non_json_value_refused_and_not_stored(self):
        with self.assertRaises(TypeError):
            self.mem.remember("bad", object())
        self.assertIsNone(self.mem.recall("bad"))


class TestSecretRefusal(MemoryTestCase):
    def test_secret_key_names_refused(self):
        for key in ("password", "user_password", "api_key", "API-KEY",
                    "auth_token", "accessToken", "my_secret"):
            with self.subTest(key=key):
                with self.assertRaises(SecretRefusedError):
                    self.mem.remember(key, "hunter2")
                self.assertIsNone(self.mem.recall(key))

    def test_nested_secret_key_refused(self):
        with self.assertRaises(SecretRefusedError):
            self.mem.remember("config", {"nested": {"api_key": "sk-..."}})
        self.assertIsNone(self.mem.recall("config"))

    def test_innocent_key_still_allowed(self):
        self.assertTrue(self.mem.remember("monkey_business", "ok"))
        self.assertEqual(self.mem.recall("monkey_business"), "ok")


class TestHistoryAndStats(MemoryTestCase):
    def test_record_task_and_stats(self):
        self.mem.record_task("report file dhundho", True, "mil gayi")
        self.mem.record_task("invoice file dhundho", True, "mil gayi")
        self.mem.record_task("mail draft karo", False, "address galat")
        stats = self.mem.stats()
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["success"], 2)
        self.assertEqual(stats["failed"], 1)
        self.assertAlmostEqual(stats["success_rate"], 2 / 3)

    def test_stats_empty_is_zero(self):
        self.assertEqual(
            self.mem.stats(),
            {"total": 0, "success": 0, "failed": 0, "success_rate": 0.0},
        )

    def test_history_newest_first(self):
        self.mem.record_task("pehla kaam", True, "done")
        self.mem.record_task("dusra kaam", False, "fail")
        history = self.mem.history()
        self.assertEqual([h["task"] for h in history],
                         ["dusra kaam", "pehla kaam"])
        self.assertEqual(history[0]["ok"], False)
        self.assertEqual(history[1]["summary"], "done")


class TestRoutinesAndSuggest(MemoryTestCase):
    def test_routine_forms_after_three_successes(self):
        for name in ("report.pdf", "invoice2024.pdf", "notes.txt"):
            self.mem.record_task(f"file dhundho {name}", True, "mil gayi")
        routines = self.mem.routines()
        self.assertEqual(len(routines), 1)
        self.assertEqual(routines[0]["pattern"], "file dhundho <slot>")
        self.assertEqual(routines[0]["count"], 3)
        self.assertIn("file dhundho", routines[0]["example_task"])

    def test_routine_needs_three_successes_not_failures(self):
        self.mem.record_task("mail draft karo", True, "ok")
        self.mem.record_task("mail draft karo", True, "ok")
        self.mem.record_task("mail draft karo", False, "fail")
        self.mem.record_task("mail draft karo", False, "fail")
        self.assertEqual(self.mem.routines(), [])

    def test_suggest_from_past_success(self):
        self.mem.record_task("report file dhundho", True, "Downloads me mili")
        self.mem.record_task("website se data nikalo", True, "table mila")
        self.mem.record_task("report file delete karo", False, "fail hua")
        suggestions = self.mem.suggest("report file dhundho please")
        self.assertTrue(suggestions)
        self.assertEqual(suggestions[0]["task"], "report file dhundho")
        self.assertEqual(suggestions[0]["summary"], "Downloads me mili")
        self.assertGreater(suggestions[0]["score"], 0)
        # Failed tasks are never suggested.
        self.assertNotIn("report file delete karo",
                         [s["task"] for s in suggestions])

    def test_suggest_no_match_returns_empty(self):
        self.mem.record_task("report file dhundho", True, "mili")
        self.assertEqual(self.mem.suggest("gaana bajao zor se"), [])


class TestFilePermissions(MemoryTestCase):
    def test_db_file_permission_600(self):
        mode = stat.S_IMODE(os.stat(self.db_path).st_mode)
        self.assertEqual(mode, 0o600)

    def test_existing_loose_file_tightened_on_open(self):
        self.mem.close()
        os.chmod(self.db_path, 0o644)
        self.mem = Memory(self.db_path)
        mode = stat.S_IMODE(os.stat(self.db_path).st_mode)
        self.assertEqual(mode, 0o600)

    def test_data_survives_reopen(self):
        self.mem.remember("persist", {"x": 1})
        self.mem.record_task("kaam karo", True, "done")
        self.mem.close()
        self.mem = Memory(self.db_path)
        self.assertEqual(self.mem.recall("persist"), {"x": 1})
        self.assertEqual(self.mem.stats()["total"], 1)


if __name__ == "__main__":
    unittest.main()
