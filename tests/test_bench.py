"""Tests for sarix.bench (lane 11).

Structural contract tests: the bench must run offline, contain at least
30 real tasks, account for every task (passed + failed == total), and
render a report containing the numbers. Individual task pass/fail depends
on the other lanes' modules, so these tests deliberately do not assert a
pass count -- a missing module must show up as an honest FAIL in results,
not as a crashed bench.
"""

import tempfile
import unittest
from pathlib import Path

from sarix.bench import format_report, run_bench


class TestRunBench(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.sandbox = Path(cls._tmp.name)
        cls.result = run_bench(sandbox_dir=str(cls.sandbox))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_total_at_least_30(self):
        self.assertGreaterEqual(self.result["total"], 30)
        self.assertEqual(self.result["total"], len(self.result["results"]))

    def test_passed_plus_failed_equals_total(self):
        self.assertEqual(
            self.result["passed"] + self.result["failed"],
            self.result["total"],
        )
        actual_passed = sum(1 for r in self.result["results"] if r["ok"])
        self.assertEqual(self.result["passed"], actual_passed)
        self.assertEqual(self.result["failed"],
                         self.result["total"] - actual_passed)

    def test_result_shape(self):
        self.assertIsInstance(self.result["seconds"], float)
        self.assertGreaterEqual(self.result["seconds"], 0.0)
        for entry in self.result["results"]:
            self.assertEqual(set(entry), {"name", "ok", "seconds", "detail"})
            self.assertIsInstance(entry["name"], str)
            self.assertTrue(entry["name"])
            self.assertIsInstance(entry["ok"], bool)
            self.assertIsInstance(entry["seconds"], float)
            self.assertGreaterEqual(entry["seconds"], 0.0)
            self.assertIsInstance(entry["detail"], str)
            self.assertTrue(entry["detail"], f"empty detail for {entry['name']}")

    def test_task_names_unique(self):
        names = [r["name"] for r in self.result["results"]]
        self.assertEqual(len(names), len(set(names)))

    def test_covers_required_areas(self):
        names = [r["name"] for r in self.result["results"]]
        for prefix in ("intent_", "policy_", "file_", "browser_", "memory_",
                       "router_", "audit_", "killswitch_", "core_"):
            self.assertTrue(
                any(name.startswith(prefix) for name in names),
                f"no bench task with prefix {prefix!r}",
            )

    def test_supplied_sandbox_not_polluted(self):
        # run_bench works in a temp subfolder and cleans it up.
        self.assertEqual(list(self.sandbox.iterdir()), [])

    def test_run_bench_default_sandbox(self):
        result = run_bench()
        self.assertGreaterEqual(result["total"], 30)
        self.assertEqual(result["passed"] + result["failed"], result["total"])


class TestFormatReport(unittest.TestCase):
    def test_report_contains_numbers(self):
        result = {
            "total": 3,
            "passed": 2,
            "failed": 1,
            "seconds": 0.1234,
            "results": [
                {"name": "alpha_task", "ok": True, "seconds": 0.01,
                 "detail": "fine"},
                {"name": "beta_task", "ok": True, "seconds": 0.02,
                 "detail": "also fine"},
                {"name": "gamma_task", "ok": False, "seconds": 0.03,
                 "detail": "AssertionError: boom"},
            ],
        }
        report = format_report(result)
        self.assertIn("total=3", report)
        self.assertIn("passed=2", report)
        self.assertIn("failed=1", report)
        self.assertIn("alpha_task", report)
        self.assertIn("PASS", report)
        self.assertIn("FAIL", report)
        self.assertIn("boom", report)

    def test_report_of_real_run_contains_its_numbers(self):
        result = run_bench()
        report = format_report(result)
        self.assertIn(f"total={result['total']}", report)
        self.assertIn(f"passed={result['passed']}", report)
        self.assertIn(f"failed={result['failed']}", report)
        for entry in result["results"]:
            self.assertIn(entry["name"], report)


if __name__ == "__main__":
    unittest.main()
