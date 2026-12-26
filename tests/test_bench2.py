"""Tests for sarix.bench2 (Wave 2 lane 10: benchmark 100+ + replay).

Structural + honesty contract: combined total >= 100 (Wave 1's 52 plus
>= 48 new), every task accounted (passed + failed == total, failures keep
their real error), Wave 1 result format preserved, replay export is a
self-contained HTML player + timeline JSON, and the agent-compare format
validates real numbers and rejects inconsistent ones. Individual task
pass/fail depends on the other lanes' modules, so no pass count is
asserted -- a broken module must show as an honest FAIL, not a crash.
"""

import json
import tempfile
import unittest
from pathlib import Path

from sarix.bench2 import (
    COMPARE_SCHEMA,
    compare_document,
    compare_example,
    export_replay,
    format_report,
    render_replay_html,
    run_bench2,
    timeline_json,
    validate_compare,
)


class TestRunBench2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.sandbox = Path(cls._tmp.name)
        cls.result = run_bench2(sandbox_dir=str(cls.sandbox))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_total_at_least_100(self):
        self.assertGreaterEqual(self.result["total"], 100)
        self.assertEqual(self.result["total"], len(self.result["results"]))

    def test_wave1_plus_new_equals_total(self):
        self.assertGreaterEqual(self.result["wave1"]["total"], 52)
        self.assertGreaterEqual(self.result["wave2_new"]["total"], 48)
        self.assertEqual(
            self.result["wave1"]["total"] + self.result["wave2_new"]["total"],
            self.result["total"],
        )

    def test_passed_plus_failed_equals_total(self):
        self.assertEqual(self.result["passed"] + self.result["failed"],
                         self.result["total"])
        actual = sum(1 for r in self.result["results"] if r["ok"])
        self.assertEqual(self.result["passed"], actual)

    def test_result_shape_wave1_compatible(self):
        for entry in self.result["results"]:
            self.assertEqual(set(entry), {"name", "ok", "seconds", "detail"})
            self.assertIsInstance(entry["ok"], bool)
            self.assertGreaterEqual(entry["seconds"], 0.0)
            self.assertTrue(entry["detail"], f"empty detail {entry['name']}")

    def test_task_names_unique(self):
        names = [r["name"] for r in self.result["results"]]
        self.assertEqual(len(names), len(set(names)))

    def test_categories_cover_required_areas(self):
        for category in ("intent", "policy", "file", "browser", "memory",
                         "safety", "skills"):
            self.assertIn(category, self.result["categories"])
            bucket = self.result["categories"][category]
            self.assertEqual(bucket["passed"] + bucket["failed"],
                             bucket["total"])
            self.assertGreater(bucket["total"], 0)

    def test_supplied_sandbox_not_polluted(self):
        self.assertEqual(list(self.sandbox.iterdir()), [])

    def test_format_report_compatible(self):
        report = format_report(self.result)
        self.assertIn(f"total={self.result['total']}", report)
        self.assertIn(f"passed={self.result['passed']}", report)
        self.assertIn(f"failed={self.result['failed']}", report)


class TestReplayExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_bench2()

    def test_timeline_json_shape(self):
        doc = timeline_json(self.result)
        self.assertEqual(doc["schema"], "sarix-replay/1")
        self.assertEqual(len(doc["steps"]), self.result["total"])
        self.assertEqual(doc["passed"] + doc["failed"], doc["total"])
        offsets = [s["offset_seconds"] for s in doc["steps"]]
        self.assertEqual(offsets, sorted(offsets))
        for step in doc["steps"]:
            for key in ("index", "name", "category", "wave", "ok",
                        "seconds", "offset_seconds", "detail"):
                self.assertIn(key, step)

    def test_html_self_contained_black_acid_lime(self):
        page = render_replay_html(self.result)
        self.assertIn("#c8ff00", page)          # acid lime
        self.assertIn("#050505", page)          # black
        self.assertIn('id="timer"', page)       # timer
        self.assertIn('id="play"', page)        # step-by-step player
        self.assertIn('id="next"', page)
        self.assertIn('id="prev"', page)
        # self-contained: no external assets to fetch
        self.assertNotIn("<script src", page)
        self.assertNotIn("<link", page)
        self.assertNotIn("http://", page.replace("https://example.com", ""))
        # embedded timeline data present
        self.assertIn("sarix-replay/1", page)

    def test_export_writes_both_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = export_replay(self.result, Path(tmp) / "replay")
            doc = json.loads(Path(paths["json_path"]).read_text())
            self.assertEqual(len(doc["steps"]), self.result["total"])
            page = Path(paths["html_path"]).read_text()
            self.assertTrue(page.startswith("<!DOCTYPE html>"))

    def test_failure_shown_honestly_in_replay(self):
        fake = {
            "total": 2, "passed": 1, "failed": 1, "seconds": 0.5,
            "results": [
                {"name": "ok_task", "ok": True, "seconds": 0.2,
                 "detail": "fine"},
                {"name": "bad_task", "ok": False, "seconds": 0.3,
                 "detail": "AssertionError: boom </script><b>x</b>"},
            ],
        }
        doc = timeline_json(fake)
        self.assertEqual(doc["failed"], 1)
        self.assertFalse(doc["steps"][1]["ok"])
        page = render_replay_html(fake)
        self.assertIn("1/2 passed", page)
        # detail cannot break out of the embedded JSON script block
        self.assertNotIn("</script><b>", page)


class TestCompareFormat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_bench2()

    def test_schema_documents_all_sections(self):
        for section in ("success", "time", "cost", "steps", "safety"):
            self.assertIn(section, COMPARE_SCHEMA["fields"])

    def test_own_document_valid_and_matches_run(self):
        doc = compare_document(self.result)
        self.assertEqual(validate_compare(doc), [])
        self.assertEqual(doc["success"]["total"], self.result["total"])
        self.assertEqual(doc["success"]["passed"], self.result["passed"])
        self.assertEqual(doc["success"]["failed"], self.result["failed"])
        self.assertEqual(doc["cost"]["amount"], 0)  # offline, honest zero
        self.assertEqual(doc["steps"]["tasks"], self.result["total"])
        self.assertGreater(doc["safety"]["safety_tasks_total"], 0)

    def test_example_is_valid_template(self):
        self.assertEqual(validate_compare(compare_example()), [])

    def test_inconsistent_document_rejected(self):
        doc = compare_example()
        doc["success"] = {"total": 10, "passed": 10, "failed": 5,
                          "success_rate": 1.0}
        errors = validate_compare(doc)
        self.assertTrue(any("passed + success.failed" in e
                            or "passed + " in e for e in errors), errors)

    def test_fake_success_rate_rejected(self):
        doc = compare_example()
        doc["success"] = {"total": 100, "passed": 10, "failed": 90,
                          "success_rate": 0.99}
        doc["steps"]["tasks"] = 100
        self.assertTrue(validate_compare(doc))

    def test_missing_sections_rejected(self):
        self.assertTrue(validate_compare({"schema": "sarix-agent-compare/1"}))
        self.assertTrue(validate_compare("not a dict"))


if __name__ == "__main__":
    unittest.main()
