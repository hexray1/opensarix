"""Lane 1 tests — SarixCore + CLI. Chalao:
cd ~/workspace/sarix && python3 -m unittest tests.test_core -v
"""

import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sarix.core import SarixCore  # noqa: E402
from sarix import cli  # noqa: E402


class CoreTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.sandbox = self.root / "sandbox"
        self.sandbox.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def snapshot(self):
        return {str(p.relative_to(self.sandbox)): p.read_bytes()
                for p in sorted(self.sandbox.rglob("*")) if p.is_file()}


class TestCore(CoreTestBase):
    def test_01_file_find_and_rename_sandbox(self):
        (self.sandbox / "report.txt").write_text("namaste", encoding="utf-8")
        core = SarixCore(self.sandbox)

        found = core.do("report file dhundho")
        self.assertTrue(found["ok"], found["summary"])
        self.assertIn("report.txt", found["summary"])

        renamed = core.do("naam badlo report.txt se final-report.txt")
        self.assertTrue(renamed["ok"], renamed["summary"])
        self.assertFalse((self.sandbox / "report.txt").exists())
        self.assertEqual(
            (self.sandbox / "final-report.txt").read_text(encoding="utf-8"),
            "namaste")

    def test_02_dry_run_kuch_na_badle(self):
        (self.sandbox / "purana.txt").write_text("data", encoding="utf-8")
        before = self.snapshot()
        core = SarixCore(self.sandbox, dry_run=True)
        result = core.do("naam badlo purana.txt se naya.txt")
        self.assertTrue(result["ok"], result["summary"])
        self.assertIn("Dry-run", result["summary"])
        self.assertTrue(result["plan"], "dry-run me plan dikhna chahiye")
        self.assertEqual(result["steps"], [])
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.sandbox / "naya.txt").exists())

    def test_03_mail_draft_approval_bina_send_na_ho(self):
        core = SarixCore(self.sandbox)  # approve_fn nahi hai
        result = core.do(
            "mail draft karo dost@example.com ko "
            "subject: Hello body: Namaste dost")
        self.assertTrue(result["ok"], result["summary"])
        kinds = [a["kind"] for a in result["plan"]]
        self.assertIn("mail_draft", kinds)
        self.assertNotIn("mail_send", kinds)
        drafts = list((self.sandbox / "drafts").glob("*.eml"))
        self.assertEqual(len(drafts), 1)
        content = drafts[0].read_text(encoding="utf-8")
        self.assertIn("dost@example.com", content)
        self.assertIn("draft-not-sent", content)
        self.assertFalse(result["steps"][-1]["data"]["sent"])

    def test_04_mail_send_approval_bina_ruke(self):
        # Direct plan execution: intent lane ho ya na ho, policy gate pakka.
        core = SarixCore(self.sandbox)  # approve_fn nahi
        result = core.do("mail bhejo dost@example.com ko subject: Hi")
        # Ya to approval pending par ruka, ya intent samajh nahi aaya —
        # dono me mail gaya NAHI hona chahiye.
        self.assertFalse(result["ok"], result["summary"])
        if result["steps"]:
            self.assertFalse(
                result["steps"][-1]["data"].get("sent", False))

    def test_05_stop_intent(self):
        (self.sandbox / "a.txt").write_text("x", encoding="utf-8")
        before = self.snapshot()
        core = SarixCore(self.sandbox)
        result = core.do("ruk jao")
        self.assertTrue(result["ok"], result["summary"])
        self.assertEqual(result["intent"]["intent"], "stop")
        self.assertEqual(self.snapshot(), before)

    def test_06_kill_switch_tripped_par_ruke(self):
        (self.sandbox / "report.txt").write_text("x", encoding="utf-8")
        core = SarixCore(self.sandbox)
        core.trip_kill_switch()
        try:
            self.assertTrue(core.kill_tripped())
            result = core.do("report file dhundho")
            self.assertFalse(result["ok"], result["summary"])
            self.assertIn("Kill switch", result["summary"])
        finally:
            core.reset_kill_switch()
        self.assertFalse(core.kill_tripped())
        # reset ke baad kaam phir chale
        self.assertTrue(core.do("report file dhundho")["ok"])

    def test_07_plan_scoring_order(self):
        safe_short = [{"kind": "file_find", "params": {"pattern": "x"},
                       "description": "dhundho"}]
        safe_long = [{"kind": "file_list", "params": {"path": "."},
                      "description": "list"},
                     {"kind": "file_find", "params": {"pattern": "x"},
                      "description": "dhundho"}]
        risky = [{"kind": "pay", "params": {"amount": "500"},
                  "description": "pay karo"}]
        ordered = SarixCore.score_plans([risky, safe_long, safe_short])
        self.assertIs(ordered[0], safe_short)
        self.assertIs(ordered[-1], risky)
        self.assertGreater(SarixCore.score_plan(safe_short),
                           SarixCore.score_plan(safe_long))

    def test_08_unknown_task_sachha_fail(self):
        core = SarixCore(self.sandbox)
        result = core.do("mars par teleport karo abhi")
        self.assertFalse(result["ok"])
        self.assertEqual(result["steps"], [])
        self.assertIn("Samajh nahi aaya", result["summary"])

    def test_09_approval_callback_delete(self):
        (self.sandbox / "faltu.txt").write_text("x", encoding="utf-8")
        # Bina approval: delete nahi hona chahiye
        core = SarixCore(self.sandbox)
        denied = core.do("faltu.txt delete karo")
        if denied["intent"]["intent"] == "file_delete":
            self.assertFalse(denied["ok"], denied["summary"])
            self.assertTrue((self.sandbox / "faltu.txt").exists())
            # Approval ke saath: trash me jaye, asli delete nahi
            asked = []
            core2 = SarixCore(
                self.sandbox,
                approve_fn=lambda a: asked.append(a["kind"]) or True)
            done = core2.do("faltu.txt delete karo")
            self.assertTrue(done["ok"], done["summary"])
            self.assertIn("file_delete", asked)
            self.assertFalse((self.sandbox / "faltu.txt").exists())
            self.assertTrue(list((self.sandbox / ".trash").glob("faltu.txt*")))

    def test_10_path_traversal_reject(self):
        (self.root / "secret-outside.txt").write_text("raaz", encoding="utf-8")
        core = SarixCore(self.sandbox)
        result = core.do("../secret-outside.txt padho")
        self.assertFalse(result["ok"], result["summary"])
        self.assertNotIn("raaz", result["summary"])
        for step in result["steps"]:
            self.assertNotIn("raaz", step["output"])

    def test_11_web_extract_local_file(self):
        page = self.sandbox / "page.html"
        page.write_text(
            "<html><head><title>Sarix Test Page</title></head>"
            "<body><h1>Namaste Duniya</h1>"
            "<a href='https://example.com'>Example</a></body></html>",
            encoding="utf-8")
        core = SarixCore(self.sandbox)
        result = core.do(f"website se data nikalo {page.as_uri()}")
        self.assertTrue(result["ok"], result["summary"])
        self.assertIn("Namaste Duniya", result["steps"][-1]["output"])

    def test_12_result_shape_contract(self):
        core = SarixCore(self.sandbox)
        result = core.do("ruk jao")
        for key in ("ok", "task", "intent", "plan", "steps",
                    "seconds", "summary"):
            self.assertIn(key, result)
        step = result["steps"][0]
        for key in ("ok", "action", "output", "data", "error", "seconds"):
            self.assertIn(key, step)


class TestCli(CoreTestBase):
    def test_13_cli_help(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["--help"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        for word in ("do", "bench", "skill", "mcp", "--dry-run", "--yes"):
            self.assertIn(word, text)

    def test_14_cli_help_subprocess_entry(self):
        repo = Path(__file__).resolve().parent.parent
        proc = subprocess.run(
            [sys.executable, "-m", "sarix.cli", "--help"],
            cwd=repo, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Sarix", proc.stdout)

    def test_15_cli_do_dry_run(self):
        (self.sandbox / "report.txt").write_text("x", encoding="utf-8")
        before = self.snapshot()
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["do", "naam badlo report.txt se naya.txt",
                             "--dry-run", "--sandbox", str(self.sandbox)])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("Dry-run", out.getvalue())
        self.assertEqual(self.snapshot(), before)

    def test_16_cli_unknown_command(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["udaan-bharo"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
