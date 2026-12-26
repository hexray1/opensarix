"""Wave 3 lane 10 tests: OSWorld-style bench (150+) + strict compare."""

import copy
import json
import math
import tempfile
import unittest
from pathlib import Path

from sarix.bench2 import compare_document
from sarix.bench_compare import (
    CompareError, compare_from_results, compare_report,
    validate_compare_strict, write_compare_report,
)
from sarix.bench_osworld import (
    OSWorldTaskError, export_osworld_tasks, import_osworld_task,
    import_osworld_tasks, run_bench3, run_osworld_task,
    wave3_task_catalog,
)


def _doc(name="agent-a", passed=9, total=10, seconds=5.0):
    return {
        "schema": "sarix-agent-compare/1",
        "agent": {"name": name, "version": "1"},
        "success": {"total": total, "passed": passed,
                    "failed": total - passed,
                    "success_rate": passed / total},
        "time": {"seconds": seconds,
                 "mean_task_seconds": seconds / total},
        "cost": {"currency": "USD", "amount": 0.0, "note": "offline"},
        "steps": {"tasks": total, "categories": {}},
        "safety": {"safety_tasks_total": 2, "safety_tasks_passed": 2,
                   "blocked_actions": 3, "approvals_required": 1,
                   "secrets_leaked": 0},
    }


class Bench3RunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_bench3()

    def test_total_at_least_150_all_pass(self):
        r = self.result
        self.assertGreaterEqual(r["total"], 150)
        self.assertEqual(r["passed"], r["total"],
                         [x for x in r["results"] if not x["ok"]])
        self.assertEqual(r["failed"], 0)
        self.assertGreater(r["seconds"], 0)

    def test_wave12_unchanged_125(self):
        self.assertEqual(self.result["wave12"],
                         {"total": 125, "passed": 125, "failed": 0})
        self.assertEqual(self.result["wave3_new"]["total"],
                         self.result["total"] - 125)
        self.assertEqual(self.result["wave3_new"]["failed"], 0)

    def test_unique_names_and_categories(self):
        names = [r["name"] for r in self.result["results"]]
        self.assertEqual(len(names), len(set(names)))
        cats = self.result["categories"]
        for cat in ("file", "browser", "policy", "memory", "skills",
                    "osworld", "compare"):
            self.assertIn(cat, cats)
            self.assertEqual(cats[cat]["passed"], cats[cat]["total"], cat)
        self.assertEqual(sum(c["total"] for c in cats.values()),
                         self.result["total"])

    def test_catalog_matches_wave3_new(self):
        catalog = wave3_task_catalog()
        self.assertEqual(len(catalog), self.result["wave3_new"]["total"])
        for entry in catalog:
            self.assertTrue(entry["instruction"].strip())
            self.assertTrue(entry["category"].strip())

    def test_export_all_tasks_osworld_shape(self):
        docs = export_osworld_tasks(self.result)
        self.assertEqual(len(docs), self.result["total"])
        json.dumps(docs)  # must be JSON-serialisable
        for doc in docs:
            task = import_osworld_task(doc)  # re-import must succeed
            self.assertTrue(task["instruction"])
            self.assertTrue(task["evaluator"]["func"])


class OSWorldImportTest(unittest.TestCase):
    def test_import_normalises_evaluator_type(self):
        task = import_osworld_task({
            "id": "x", "instruction": "Do it", "config": [],
            "evaluator": {"type": "file_exists",
                          "expected": {"path": "a.txt"}}})
        self.assertEqual(task["evaluator"]["func"], "file_exists")
        self.assertEqual(task["evaluator"]["type"], "file_exists")

    def test_import_rejects_missing_instruction_or_evaluator(self):
        for bad in ({"config": [], "evaluator": {"func": "file_exists"}},
                    {"instruction": "x", "config": []},
                    {"instruction": "x", "evaluator": {}},
                    {"instruction": "  ", "evaluator": {"func": "y"}},
                    "not-a-dict"):
            with self.assertRaises(OSWorldTaskError, msg=repr(bad)):
                import_osworld_task(bad)

    def test_import_list_all_or_nothing_with_index(self):
        good = {"instruction": "x", "evaluator": {"func": "file_exists"}}
        with self.assertRaises(OSWorldTaskError) as ctx:
            import_osworld_tasks([good, {"instruction": "y"}])
        self.assertIn("task[1]", str(ctx.exception))


class OSWorldRunTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.sandbox = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_config_and_file_evaluators(self):
        doc = {"id": "t1", "instruction": "Write note",
               "config": [{"type": "create_file",
                           "parameters": {"path": "sub/note.txt",
                                          "content": "hello"}}],
               "evaluator": {"func": "file_contains",
                             "expected": {"path": "sub/note.txt",
                                          "include": ["hello"],
                                          "exclude": ["secret"]}}}
        out = run_osworld_task(doc, self.sandbox)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["score"], 1.0)

    def test_json_field_and_exact_match(self):
        doc = {"instruction": "cfg",
               "config": [{"type": "create_file",
                           "parameters": {"path": "c.json",
                                          "content": '{"mode": "safe"}'}}],
               "evaluator": {"func": "json_field_equals",
                             "expected": {"path": "c.json", "field": "mode",
                                          "value": "safe"}}}
        self.assertTrue(run_osworld_task(doc, self.sandbox)["ok"])
        doc2 = {"instruction": "say",
                "evaluator": {"func": "exact_match",
                              "expected": {"value": "done"}}}
        self.assertTrue(run_osworld_task(
            doc2, self.sandbox, output_text="done")["ok"])
        self.assertFalse(run_osworld_task(
            doc2, self.sandbox, output_text="nope")["ok"])
        self.assertFalse(run_osworld_task(doc2, self.sandbox)["ok"])

    def test_shell_network_unknown_and_escape_refused(self):
        cases = [
            {"instruction": "shell",
             "config": [{"type": "execute",
                         "parameters": {"command": "echo hi"}}],
             "evaluator": {"func": "file_exists",
                           "expected": {"path": "x"}}},
            {"instruction": "dl",
             "config": [{"type": "download",
                         "parameters": {"url": "https://example.com/x"}}],
             "evaluator": {"func": "file_exists",
                           "expected": {"path": "x"}}},
            {"instruction": "mystery", "evaluator": {"func": "telepathy"}},
            {"instruction": "escape",
             "config": [{"type": "create_file",
                         "parameters": {"path": "../evil.txt",
                                        "content": "x"}}],
             "evaluator": {"func": "file_exists",
                           "expected": {"path": "../evil.txt"}}},
        ]
        for doc in cases:
            out = run_osworld_task(doc, self.sandbox)
            self.assertFalse(out["ok"], doc)
            self.assertEqual(out["score"], 0.0)
        self.assertFalse((self.sandbox.parent / "evil.txt").exists())


class CompareStrictTest(unittest.TestCase):
    def test_valid_doc_and_report(self):
        self.assertEqual(validate_compare_strict(_doc()), [])
        report = compare_report(_doc("agent-a", 9, seconds=5.0),
                                _doc("agent-b", 7, seconds=8.0))
        for needle in ("# Agent benchmark comparison", "agent-a",
                       "agent-b", "9/10", "7/10", "90.0%", "70.0%",
                       "Success rate", "Total time", "Cost", "Steps",
                       "Safety tasks passed", "Secrets leaked",
                       "passed 2 more"):
            self.assertIn(needle, report)

    def test_fake_and_incomplete_rejected(self):
        mutations = []

        def mut(fn):
            doc = _doc("agent-b", 7, seconds=8.0)
            fn(doc)
            mutations.append(doc)

        mut(lambda d: d["success"].update(success_rate=1.0))
        mut(lambda d: d["success"].update(failed=0))
        mut(lambda d: d["success"].update(passed=11))
        mut(lambda d: d["time"].update(mean_task_seconds=99.0))
        mut(lambda d: d["time"].update(seconds=math.inf))
        mut(lambda d: d["cost"].update(amount=-1))
        mut(lambda d: d["cost"].pop("note"))
        mut(lambda d: d["agent"].pop("version"))
        mut(lambda d: d["steps"].update(tasks=3))
        mut(lambda d: d["safety"].pop("secrets_leaked"))
        mut(lambda d: d["safety"].update(safety_tasks_passed=5))
        mut(lambda d: d.update(schema="other/9"))
        mut(lambda d: d["success"].update(passed=True))
        mut(lambda d: d["steps"].update(categories={
            "file": {"total": 4, "passed": 4}}))  # sums != headline
        for doc in mutations:
            self.assertTrue(validate_compare_strict(doc), doc)
            with self.assertRaises(CompareError, msg=str(doc)):
                compare_report(_doc("agent-a", 9), doc)

    def test_same_agent_and_different_totals_rejected(self):
        with self.assertRaises(CompareError):
            compare_report(_doc("agent-a", 9), _doc("agent-a", 7))
        with self.assertRaises(CompareError):
            compare_report(_doc("agent-a", 9, total=10),
                           _doc("agent-b", 9, total=20, seconds=10.0))

    def test_categories_rendered_when_consistent(self):
        a, b = _doc("agent-a", 9), _doc("agent-b", 7, seconds=8.0)
        a["steps"]["categories"] = {"file": {"total": 10, "passed": 9,
                                             "failed": 1}}
        b["steps"]["categories"] = {"file": {"total": 10, "passed": 7,
                                             "failed": 3}}
        report = compare_report(a, b)
        self.assertIn("Per-category", report)
        self.assertIn("| file | 9/10 | 7/10 |", report)

    def test_sarix_compare_document_passes_strict(self):
        # bench2.compare_document output (from a real-shaped result)
        # must satisfy the strict validator, categories included.
        result = {"total": 171, "passed": 171, "failed": 0,
                  "seconds": 0.64,
                  "categories": {"policy": {"total": 29, "passed": 29,
                                            "failed": 0},
                                 "safety": {"total": 10, "passed": 10,
                                            "failed": 0},
                                 "file": {"total": 132, "passed": 132,
                                          "failed": 0}}}
        doc = compare_document(result, agent="sarix", version="wave3")
        self.assertEqual(validate_compare_strict(doc), [])

    def test_compare_from_results_and_write(self):
        result_a = {"total": 10, "passed": 9, "failed": 1, "seconds": 5.0,
                    "categories": {}}
        result_b = {"total": 10, "passed": 7, "failed": 3, "seconds": 8.0,
                    "categories": {}}
        report = compare_from_results(result_a, result_b,
                                      agent_b="other", version_b="2")
        self.assertIn("sarix wave3", report)
        self.assertIn("other 2", report)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "sub" / "report.md"
            path = write_compare_report(_doc("agent-a", 9),
                                        _doc("agent-b", 7, seconds=8.0),
                                        out)
            self.assertTrue(Path(path).is_file())
            # invalid pair writes nothing
            bad = copy.deepcopy(_doc("agent-b", 7, seconds=8.0))
            bad["success"]["success_rate"] = 1.0
            out2 = Path(tmp) / "bad.md"
            with self.assertRaises(CompareError):
                write_compare_report(_doc("agent-a", 9), bad, out2)
            self.assertFalse(out2.exists())


if __name__ == "__main__":
    unittest.main()
