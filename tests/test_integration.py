"""Integration smoke tests for Sarix Wave 1 (Lane 12).

Every other lane's module is imported behind a guard: if a module has not
landed yet, its test is SKIPPED (counted as a skip, never a failure and
never a fake pass). When the module exists, a real smoke test runs against
the contract shapes in CONTRACT.md:

    Action     = {"kind": str, "params": dict, "description": str}
    StepResult = {"ok": bool, "action": Action, "output": str,
                  "data": dict, "error": str|None, "seconds": float}
    Intent     = {"intent": str, "slots": dict, "confidence": float, "raw": str}
    Decision   = {"allowed": bool, "tier": "T0".."T5",
                  "needs_approval": bool, "reason": str}

All tests run offline: temp dirs, data: URLs, and the offline rule router.
Run from the repo root:  python3 -m unittest tests.test_integration -v
"""

import importlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def import_or_skip(testcase, module_name):
    """Import a sibling lane's module, or skip this test if it is absent."""
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        testcase.skipTest(f"{module_name} not landed yet ({exc})")


def action(kind, **params):
    return {"kind": kind, "params": params, "description": f"integration {kind}"}


class TestPackageAndDocs(unittest.TestCase):
    def test_version(self):
        import sarix

        self.assertEqual(sarix.__version__, "0.1.0")

    def test_docs_and_license_exist(self):
        for name in ("README.md", "LICENSE", "TRADEMARK.md", "SECURITY.md",
                     "CONTRIBUTING.md", ".gitignore"):
            path = ROOT / name
            self.assertTrue(path.is_file(), f"missing {name}")
            self.assertGreater(path.stat().st_size, 200, f"{name} looks empty")

    def test_license_is_apache_2_full_text(self):
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        for marker in ("Apache License", "Version 2.0, January 2004",
                       "Grant of Copyright License", "Grant of Patent License",
                       "Redistribution", "Trademarks", "Disclaimer of Warranty",
                       "Limitation of Liability", "END OF TERMS AND CONDITIONS"):
            self.assertIn(marker, text)

    def test_five_skills_exist_with_frontmatter(self):
        for skill in ("files", "web-extract", "mail-draft", "csv-excel",
                      "tally-gst-note"):
            path = ROOT / "skills" / skill / "SKILL.md"
            self.assertTrue(path.is_file(), f"missing skill {skill}")
            text = path.read_text(encoding="utf-8")
            self.assertIn(f"name: {skill}", text)
            self.assertIn("description:", text)


class TestIntent(unittest.TestCase):
    def test_hinglish_file_find_and_stop(self):
        intent = import_or_skip(self, "sarix.intent")
        result = intent.parse("report file dhundho")
        self.assertIsInstance(result, dict)
        for key in ("intent", "slots", "confidence", "raw"):
            self.assertIn(key, result)
        self.assertEqual(result["intent"], "file_find")
        self.assertEqual(intent.parse("ruk")["intent"], "stop")


class TestPolicyAuditKillSwitch(unittest.TestCase):
    def test_policy_tiers(self):
        policy = import_or_skip(self, "sarix.policy")
        engine = policy.PolicyEngine()

        read = engine.decide(action("file_read", path="a.txt"))
        for key in ("allowed", "tier", "needs_approval", "reason"):
            self.assertIn(key, read)
        self.assertEqual(read["tier"], "T0")
        self.assertTrue(read["allowed"])
        self.assertFalse(read["needs_approval"])

        send = engine.decide(action("mail_send", to="a@example.com"))
        self.assertEqual(send["tier"], "T2")
        self.assertTrue(send["needs_approval"])

        delete = engine.decide(action("file_delete", path="a.txt"))
        self.assertEqual(delete["tier"], "T3")
        self.assertTrue(delete["needs_approval"])

        pay = engine.decide(action("pay", amount=100))
        self.assertEqual(pay["tier"], "T4")
        self.assertTrue(pay["needs_approval"], "pay must never be auto-approved")

    def test_audit_hash_chain(self):
        audit = import_or_skip(self, "sarix.audit")
        with tempfile.TemporaryDirectory() as tmp:
            log = audit.AuditLog(str(Path(tmp) / "audit.jsonl"))
            first = log.append({"event": "integration", "n": 1})
            second = log.append({"event": "integration", "n": 2})
            self.assertIn("hash", first)
            self.assertIn("hash", second)
            self.assertNotEqual(first["hash"], second["hash"])
            verdict = log.verify()
            self.assertTrue(verdict["ok"], verdict)
            self.assertEqual(verdict["count"], 2)

    def test_kill_switch(self):
        killswitch = import_or_skip(self, "sarix.killswitch")
        with tempfile.TemporaryDirectory() as tmp:
            switch = killswitch.KillSwitch(str(Path(tmp) / "killswitch"))
            self.assertFalse(switch.tripped())
            switch.trip()
            self.assertTrue(switch.tripped())
            switch.reset()
            self.assertFalse(switch.tripped())


class TestLinuxOperator(unittest.TestCase):
    def test_sandbox_write_read_list_rename_and_escape_rejected(self):
        linux_op = import_or_skip(self, "sarix.linux_op")
        with tempfile.TemporaryDirectory() as tmp:
            op = linux_op.LinuxOperator(tmp)

            wrote = op.execute(action("file_write", path="note.txt",
                                      content="namaste Sarix"))
            self.assertTrue(wrote["ok"], wrote)

            read = op.execute(action("file_read", path="note.txt"))
            self.assertTrue(read["ok"], read)
            self.assertIn("namaste Sarix", read["output"] + str(read["data"]))

            listed = op.execute(action("file_list", path="."))
            self.assertTrue(listed["ok"], listed)
            self.assertIn("note.txt", listed["output"] + str(listed["data"]))

            renamed = op.execute(action("file_rename", path="note.txt",
                                        new_path="renamed.txt"))
            if not renamed["ok"]:  # tolerate alternate param spelling
                renamed = op.execute(action("file_rename", source="note.txt",
                                            destination="renamed.txt"))
            self.assertTrue(renamed["ok"], renamed)
            self.assertTrue((Path(tmp) / "renamed.txt").is_file())

            escape = op.execute(action("file_read", path="../outside.txt"))
            self.assertFalse(escape["ok"], "sandbox escape must be rejected")


class TestBrowserOp(unittest.TestCase):
    def test_extract_data_url_offline(self):
        browser_op = import_or_skip(self, "sarix.browser_op")
        url = ("data:text/html,<html><head><title>Sarix Test</title></head>"
               "<body><p>Hello operator</p>"
               "<a href='https://example.com'>Example</a></body></html>")
        page = browser_op.fetch_page(url)
        self.assertIsInstance(page, dict)
        for key in ("ok", "title", "text", "links", "forms", "error"):
            self.assertIn(key, page)
        self.assertTrue(page["ok"], page)
        self.assertIn("Sarix Test", page["title"])
        self.assertIn("Hello operator", page["text"])


class TestRouterOffline(unittest.TestCase):
    def test_offline_rule_engine_without_keys(self):
        router = import_or_skip(self, "sarix.router")
        keys = ("NVIDIA_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY",
                "OPENROUTER_API_KEY", "OLLAMA_HOST")
        with mock.patch.dict(os.environ, {}, clear=False):
            for key in keys:
                os.environ.pop(key, None)
            model_router = router.ModelRouter()
            available = model_router.available()
            self.assertIsInstance(available, list)
            result = model_router.complete("namaste, tum kaun ho?")
            self.assertIsInstance(result, dict)
            for key in ("ok", "text", "provider", "error"):
                self.assertIn(key, result)
            self.assertEqual(result["provider"], "offline-rule")


class TestMemory(unittest.TestCase):
    def test_remember_recall_and_task_history(self):
        memory = import_or_skip(self, "sarix.memory")
        with tempfile.TemporaryDirectory() as tmp:
            mem = memory.Memory(str(Path(tmp) / "memory.db"))
            mem.remember("favourite_colour", "acid lime")
            recalled = mem.recall("favourite_colour")
            self.assertIn("acid lime", str(recalled))
            mem.record_task("report file dhundho", True, "found report.txt")
            self.assertIsInstance(mem.routines(), list)
            self.assertIsInstance(mem.suggest("report file dhundho"), list)


class TestVision(unittest.TestCase):
    def test_honest_error_and_changed_regions(self):
        vision = import_or_skip(self, "sarix.vision")
        engine = vision.VisionEngine()
        with tempfile.TemporaryDirectory() as tmp:
            missing = engine.describe_image(str(Path(tmp) / "nope.png"))
            self.assertIsInstance(missing, dict)
            for key in ("ok", "text", "engine", "error"):
                self.assertIn(key, missing)
            self.assertFalse(missing["ok"], "missing image must not fake OCR text")
        regions = engine.changed_regions(b"same-bytes", b"same-bytes")
        self.assertIsInstance(regions, list)


class TestBench(unittest.TestCase):
    def test_bench_runs_and_reports_honestly(self):
        bench = import_or_skip(self, "sarix.bench")
        with tempfile.TemporaryDirectory() as tmp:
            report = bench.run_bench(tmp)
        for key in ("total", "passed", "failed", "seconds", "results"):
            self.assertIn(key, report)
        self.assertGreaterEqual(report["total"], 30)
        self.assertEqual(report["passed"] + report["failed"], report["total"])
        self.assertEqual(len(report["results"]), report["total"])
        for entry in report["results"]:
            for key in ("name", "ok", "seconds", "detail"):
                self.assertIn(key, entry)


class TestOptionalServersImport(unittest.TestCase):
    def test_mcp_server_imports(self):
        import_or_skip(self, "sarix.mcp_server")

    def test_ui_server_imports(self):
        import_or_skip(self, "sarix.ui_server")


class TestCore(unittest.TestCase):
    def test_core_do_dry_run_shape(self):
        core = import_or_skip(self, "sarix.core")
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "report.txt").write_text("quarterly numbers", encoding="utf-8")
            engine = core.SarixCore(tmp, dry_run=True)
            result = engine.do("report file dhundho")
            self.assertIsInstance(result, dict)
            for key in ("ok", "task", "intent", "plan", "steps", "seconds", "summary"):
                self.assertIn(key, result)
            self.assertIsInstance(result["plan"], list)
            self.assertIsInstance(result["steps"], list)


class TestCliSubprocess(unittest.TestCase):
    def test_cli_help(self):
        if not (ROOT / "sarix" / "cli.py").is_file():
            self.skipTest("sarix/cli.py not landed yet")
        proc = subprocess.run(
            [sys.executable, "-m", "sarix.cli", "--help"],
            cwd=ROOT, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        output = (proc.stdout + proc.stderr).lower()
        self.assertIn("sarix", output)
        self.assertIn("do", output)


if __name__ == "__main__":
    unittest.main()
