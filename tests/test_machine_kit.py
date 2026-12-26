"""Tests for sarix.machine_kit (Wave 3, Lane 1).

Run from ~/workspace/sarix:
    python3 -m unittest tests.test_machine_kit -v
    (pytest ho to: python3 -m pytest tests/test_machine_kit.py -q)

Sach ki seema: build machine headless Linux hai -- Windows/macOS/Android
asli machine yahan nahi hai. Isliye yahan SIMULATED contract test chalte
hain: fake probe results se report banta hai, critical fail/skip par
label nahi badalta, simulated report par bhi nahi badalta. Asli label
sirf asli machine ki report se badlega.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sarix.machine_kit import (
    ProbeResult,
    build_report,
    decide_label,
    detect_platform,
    main,
    probes_for,
    render_markdown,
    run_kit,
    simulated_results,
    write_report,
)

SECRET_TOKEN = "test-token-jo-report-me-nahi-aana-chahiye-123456"


def fake_results(target, overrides=None):
    """Saare probe pass (saboot ke saath), overrides se kuch badlo."""
    overrides = overrides or {}
    results = []
    for definition in probes_for(target):
        status, evidence = overrides.get(
            definition.id, ("pass", f"saboot: {definition.id} chala"))
        results.append(ProbeResult(definition.id, status, evidence))
    return results


class FakeOperator:
    """Desktop adapter ka nakli roop -- koi asli screen nahi."""

    platform_name = "linux"
    tested_status = "untested"
    tested_note = "fake -- sirf kit test ke liye"

    def __init__(self, reject_bad_args=True):
        self.calls = []
        self.reject_bad_args = reject_bad_args

    def available(self):
        return True, "fake hamesha available"

    def list_windows(self):
        self.calls.append("list_windows")
        return {"ok": True, "error": None, "windows": [{
            "id": "w1", "title": "Private Title | pipe ke saath",
            "app": "FakeApp", "pid": 42,
            "bounds": {"x": 0, "y": 0, "width": 800, "height": 600},
            "focused": True,
        }]}

    def focus(self, window_id):
        self.calls.append(("focus", window_id))
        if not window_id:
            if self.reject_bad_args:
                return {"ok": False, "error": "window_id required"}
            return {"ok": True, "error": None}
        return {"ok": True, "error": None}

    def click(self, x, y):
        self.calls.append(("click", x, y))
        if x < 0 or y < 0:
            if self.reject_bad_args:
                return {"ok": False, "error": "coordinates >= 0 chahiye"}
            return {"ok": True, "error": None}
        return {"ok": True, "error": None}

    def type(self, text):
        self.calls.append(("type", text))
        if not text:
            if self.reject_bad_args:
                return {"ok": False, "error": "text khaali hai"}
            return {"ok": True, "error": None}
        return {"ok": True, "error": None}

    def read_tree(self, window_id=None, max_depth=6):
        self.calls.append(("read_tree", window_id))
        return {"ok": True, "error": None, "tree": {
            "role": "Window", "name": "Fake", "bounds": None,
            "children": [{"role": "Button", "name": "OK",
                          "bounds": None, "children": []}],
        }}


class FakeCompanionHTTP:
    """Companion server ka nakli HTTP -- state ke saath."""

    def __init__(self):
        self.calls = []
        self.tripped = False
        self.approval_status = None

    def __call__(self, method, url, token, body):
        self.calls.append((method, url, token, body))
        path = url.split("8766", 1)[-1]
        if token != SECRET_TOKEN and path != "/api/status":
            return 401, {"ok": False, "error": "token chahiye"}
        if path == "/api/health":
            return 200, {"ok": True, "app": "Sarix", "companion": True}
        if path == "/api/status":
            if token != SECRET_TOKEN:
                return 401, {"ok": False, "error": "token chahiye"}
            return 200, {"ok": True, "killswitch_tripped": self.tripped,
                         "pending_approvals": 0, "audit": {"ok": True},
                         "lan_exposed": True}
        if path == "/api/approvals" and method == "POST":
            self.approval_status = "pending"
            return 201, {"ok": True, "approval": {
                "id": "abc123", "status": "pending"}}
        if path == "/api/approvals/abc123":
            return 200, {"ok": True, "approval": {
                "id": "abc123", "status": self.approval_status}}
        if path == "/api/approvals/abc123/reject":
            self.approval_status = "rejected"
            return 200, {"ok": True, "approval": {
                "id": "abc123", "status": "rejected", "executed": False}}
        if path == "/api/command":
            return 200, {"ok": True, "executed": False,
                         "intent": {"intent": "search"}}
        if path == "/api/killswitch/trip":
            self.tripped = True
            return 200, {"ok": True, "killswitch_tripped": True}
        if path == "/api/killswitch/reset":
            if not (body or {}).get("confirm"):
                return 400, {"ok": False, "error": "confirm chahiye"}
            self.tripped = False
            return 200, {"ok": True, "killswitch_tripped": False}
        return 404, {"ok": False, "error": "route nahi hai"}


class DetectPlatformTest(unittest.TestCase):
    def test_mapping(self):
        self.assertEqual(detect_platform("win32", {}), "windows")
        self.assertEqual(detect_platform("darwin", {}), "macos")
        self.assertEqual(detect_platform("linux", {}), "linux")
        self.assertEqual(detect_platform("android", {}), "android")
        self.assertEqual(
            detect_platform("linux", {"ANDROID_ROOT": "/system"}),
            "android")
        self.assertEqual(detect_platform("freebsd", {}), "unknown")


class ProbeDefinitionsTest(unittest.TestCase):
    def test_each_target_has_unique_ids_and_critical_probes(self):
        for target in ("windows", "macos", "android", "linux"):
            definitions = probes_for(target)
            ids = [d.id for d in definitions]
            self.assertEqual(len(ids), len(set(ids)), target)
            self.assertTrue(any(d.critical for d in definitions), target)
            self.assertTrue(any(d.kind == "manual" and d.critical
                                for d in definitions), target)

    def test_platform_specific_probes(self):
        windows = {d.id for d in probes_for("windows")}
        macos = {d.id for d in probes_for("macos")}
        android = {d.id for d in probes_for("android")}
        self.assertIn("pywinauto_import", windows)
        self.assertIn("accessibility_permission", macos)
        self.assertIn("pyobjc_imports", macos)
        self.assertIn("phone_approval_card", android)
        self.assertIn("companion_killswitch_roundtrip", android)
        for desktop in (windows, macos):
            for probe_id in ("list_windows", "read_tree", "click_input",
                             "type_input", "input_visually_confirmed"):
                self.assertIn(probe_id, desktop)

    def test_bad_target(self):
        with self.assertRaises(ValueError):
            probes_for("plan9")


class LabelRuleTest(unittest.TestCase):
    """Label ka niyam: sab critical pass tabhi 'tested'."""

    def test_all_critical_pass_with_evidence_is_eligible(self):
        for target in ("windows", "macos", "android"):
            report = build_report(target, fake_results(target),
                                  simulated=False,
                                  label_before="untested")
            self.assertTrue(report["label"]["eligible"], target)
            self.assertEqual(report["label"]["after"], "tested", target)
            self.assertEqual(report["label"]["reasons"], [], target)

    def test_critical_fail_blocks_label(self):
        results = fake_results(
            "windows", {"read_tree": ("fail", "UIA tree error: ...")})
        report = build_report("windows", results, simulated=False)
        self.assertFalse(report["label"]["eligible"])
        self.assertEqual(report["label"]["after"], "untested")
        self.assertTrue(any("read_tree" in r
                            for r in report["label"]["reasons"]))

    def test_critical_skip_blocks_label(self):
        results = fake_results(
            "macos",
            {"accessibility_permission": ("skip", "permission nahi mili")})
        report = build_report("macos", results, simulated=False)
        self.assertFalse(report["label"]["eligible"])
        self.assertEqual(report["label"]["after"], "untested")

    def test_missing_critical_blocks_label(self):
        results = [r for r in fake_results("android")
                   if r.id != "phone_approval_card"]
        report = build_report("android", results, simulated=False)
        self.assertFalse(report["label"]["eligible"])
        self.assertTrue(any("phone_approval_card" in r
                            for r in report["label"]["reasons"]))

    def test_empty_evidence_blocks_label(self):
        results = fake_results("windows", {"list_windows": ("pass", "  ")})
        report = build_report("windows", results, simulated=False)
        self.assertFalse(report["label"]["eligible"])
        self.assertTrue(any("saboot khaali" in r
                            for r in report["label"]["reasons"]))

    def test_noncritical_fail_does_not_block_but_is_noted(self):
        results = fake_results(
            "windows",
            {"elevated_window_note": ("fail", "admin window par fail")})
        report = build_report("windows", results, simulated=False)
        self.assertTrue(report["label"]["eligible"])
        self.assertEqual(report["label"]["after"], "tested")
        self.assertTrue(report["label"]["notes"])

    def test_duplicate_and_unknown_block_label(self):
        results = fake_results("windows")
        results.append(ProbeResult("list_windows", "pass", "dobara"))
        results.append(ProbeResult("koi_ajnabee_probe", "pass", "saboot"))
        report = build_report("windows", results, simulated=False)
        self.assertFalse(report["label"]["eligible"])

    def test_empty_results_block_label(self):
        report = build_report("windows", [], simulated=False)
        self.assertFalse(report["label"]["eligible"])
        self.assertEqual(report["summary"]["critical_pass"], 0)

    def test_simulated_all_pass_never_changes_label(self):
        """Simulated contract ka dil: fake pass = label waisa ka waisa."""
        for target in ("windows", "macos", "android", "linux"):
            report = build_report(
                target, simulated_results(target, "pass"),
                simulated=True, label_before="untested")
            self.assertFalse(report["label"]["eligible"], target)
            self.assertEqual(report["label"]["after"], "untested", target)
            self.assertTrue(report["simulated"], target)
            self.assertTrue(any("SIMULATED" in r
                                for r in report["label"]["reasons"]),
                            target)

    def test_decide_label_direct(self):
        definitions = probes_for("windows")
        label = decide_label(fake_results("windows"), definitions,
                             simulated=True, label_before="untested")
        self.assertEqual(label["after"], "untested")
        label = decide_label(fake_results("windows"), definitions,
                             simulated=False, label_before="untested")
        self.assertEqual(label["after"], "tested")


class ReportFormatTest(unittest.TestCase):
    def test_json_and_markdown_roundtrip(self):
        report = build_report(
            "windows",
            fake_results("windows",
                         {"click_input": ("skip", "flag nahi diya | pipe")}),
            simulated=False)
        text = json.dumps(report, ensure_ascii=False)
        parsed = json.loads(text)
        self.assertEqual(parsed["app"], "Sarix")
        self.assertEqual(parsed["summary"]["skip"], 1)
        self.assertEqual(parsed["summary"]["critical_skip"], 1)
        markdown = render_markdown(report)
        self.assertIn("label NAHI badlega", markdown)
        self.assertIn("click_input", markdown)
        self.assertIn("\\| pipe", markdown)  # table escape
        self.assertIn("Agla kadam", markdown)

    def test_simulated_markdown_is_watermarked(self):
        report = build_report("macos", simulated_results("macos"),
                              simulated=True)
        self.assertIn("SIMULATED REPORT", render_markdown(report))

    def test_write_report_files(self):
        report = build_report("android", simulated_results("android"),
                              simulated=True)
        with tempfile.TemporaryDirectory() as tmp:
            json_path, md_path = write_report(
                report, str(Path(tmp) / "report"))
            self.assertTrue(json_path.exists())
            self.assertTrue(md_path.exists())
            self.assertEqual(
                json.loads(json_path.read_text(encoding="utf-8"))["target"],
                "android")
            self.assertIn("Sarix", md_path.read_text(encoding="utf-8"))


class RunKitDesktopTest(unittest.TestCase):
    def test_wrong_platform_skips_and_label_stays(self):
        """Linux machine par windows kit: sab skip, label untested hi."""
        report = run_kit(target="windows", detected="linux")
        self.assertEqual(report["label"]["after"], "untested")
        self.assertFalse(report["label"]["eligible"])
        self.assertEqual(report["summary"]["fail"], 0)
        self.assertGreater(report["summary"]["skip"], 0)
        self.assertEqual(report["adapter"]["tested_status"], "untested")

    def test_fake_operator_full_pass_needs_manual_evidence(self):
        operator = FakeOperator()
        report = run_kit(
            target="linux", operator=operator, detected="linux",
            allow_actions=True, allow_input=True, click_xy=(10, 10),
            type_text="SARIX-TEST-123",
            manual_pass={"input_visually_confirmed":
                         "Notepad me SARIX-TEST-123 dikha"})
        by_id = {p["id"]: p for p in report["probes"]}
        # xdotool_and_display is machine par fail/skip ho sakta hai --
        # woh is test ka vishay nahi; baaki automated probe pass hon.
        for probe_id in ("platform_match", "adapter_available",
                         "list_windows", "window_shape", "read_tree",
                         "tree_roles", "error_handling", "focus_roundtrip",
                         "click_input", "type_input",
                         "input_visually_confirmed"):
            self.assertEqual(by_id[probe_id]["status"], "pass", probe_id)
            self.assertTrue(by_id[probe_id]["evidence"].strip(), probe_id)
        self.assertIn(("click", 10, 10), operator.calls)
        self.assertIn(("type", "SARIX-TEST-123"), operator.calls)
        # Titles privacy: default report me nahi.
        self.assertNotIn("Private Title", json.dumps(report))

    def test_input_probes_skip_without_flags(self):
        operator = FakeOperator()
        report = run_kit(target="linux", operator=operator,
                         detected="linux", click_xy=(10, 10),
                         type_text="SARIX-TEST-123")
        by_id = {p["id"]: p for p in report["probes"]}
        self.assertEqual(by_id["click_input"]["status"], "skip")
        self.assertEqual(by_id["type_input"]["status"], "skip")
        self.assertEqual(by_id["focus_roundtrip"]["status"], "skip")
        self.assertFalse(report["label"]["eligible"])
        # Koi asli click/type nahi gaya (error probe ke galat-arg wale
        # call chhod kar, jo reject hue).
        real_clicks = [c for c in operator.calls
                       if isinstance(c, tuple) and c[0] == "click"
                       and c[1] >= 0]
        self.assertEqual(real_clicks, [])

    def test_error_handling_probe_catches_lax_adapter(self):
        operator = FakeOperator(reject_bad_args=False)
        report = run_kit(target="linux", operator=operator,
                         detected="linux")
        by_id = {p["id"]: p for p in report["probes"]}
        self.assertEqual(by_id["error_handling"]["status"], "fail")

    def test_injected_fake_runners_are_simulated(self):
        runners = {d.id: (lambda d=d: ProbeResult(
            d.id, "pass", "fake saboot"))
            for d in probes_for("windows")}
        report = run_kit(target="windows", detected="linux",
                         probe_runners=runners)
        self.assertTrue(report["simulated"])
        self.assertEqual(report["summary"]["fail"], 0)
        self.assertEqual(report["label"]["after"], "untested")

    def test_interactive_manual_prompt(self):
        answers = iter(["p", "phone par card dikha", "s", "s", "s", "s"])
        report = run_kit(
            target="android", detected="linux", interactive=True,
            input_fn=lambda _prompt: next(answers))
        by_id = {p["id"]: p for p in report["probes"]}
        # Pehla manual probe phone_page_loads hai.
        self.assertEqual(by_id["phone_page_loads"]["status"], "pass")
        self.assertEqual(by_id["phone_page_loads"]["evidence"],
                         "phone par card dikha")


class RunKitAndroidTest(unittest.TestCase):
    def test_no_url_no_token_skips_and_label_stays(self):
        report = run_kit(target="android", detected="linux",
                         environ={})
        self.assertEqual(report["label"]["after"], "untested")
        self.assertEqual(report["summary"]["fail"], 0)
        self.assertGreater(report["summary"]["skip"], 0)

    def test_fake_companion_full_flow_and_token_never_leaks(self):
        http = FakeCompanionHTTP()
        report = run_kit(
            target="android", detected="linux",
            companion_url="http://192.168.1.10:8766",
            companion_token=SECRET_TOKEN,
            allow_actions=True, allow_killswitch=True,
            approval_wait_seconds=0, http_client=http,
            sleep_fn=lambda _s: None,
            manual_pass={
                "phone_page_loads": "Pixel Chrome me page khula",
                "phone_approval_card": "card dikha, reject tap kiya",
                "phone_killswitch_button": "trip+reset phone se hue",
            })
        by_id = {p["id"]: p for p in report["probes"]}
        for probe_id in ("companion_health", "companion_auth_reject",
                         "companion_status",
                         "companion_approval_roundtrip",
                         "companion_command_intent",
                         "companion_killswitch_roundtrip",
                         "companion_final_status"):
            self.assertEqual(by_id[probe_id]["status"], "pass", probe_id)
        self.assertTrue(report["label"]["eligible"])
        self.assertEqual(report["label"]["after"], "tested")
        self.assertFalse(http.tripped)
        # Token report ke kisi hisse me nahi.
        self.assertNotIn(SECRET_TOKEN, json.dumps(report))
        self.assertNotIn(SECRET_TOKEN, render_markdown(report))

    def test_killswitch_probe_skips_when_already_tripped(self):
        http = FakeCompanionHTTP()
        http.tripped = True
        report = run_kit(
            target="android", detected="linux",
            companion_url="http://192.168.1.10:8766",
            companion_token=SECRET_TOKEN, allow_killswitch=True,
            http_client=http, sleep_fn=lambda _s: None)
        by_id = {p["id"]: p for p in report["probes"]}
        self.assertEqual(
            by_id["companion_killswitch_roundtrip"]["status"], "skip")
        self.assertTrue(http.tripped)  # kit ne chhua nahi

    def test_bad_companion_url_skips(self):
        report = run_kit(
            target="android", detected="linux",
            companion_url="http://192.168.1.10:8766/?token=leak",
            companion_token=SECRET_TOKEN,
            http_client=FakeCompanionHTTP())
        by_id = {p["id"]: p for p in report["probes"]}
        self.assertEqual(by_id["companion_health"]["status"], "skip")
        self.assertNotIn("leak", json.dumps(report["probes"]))


class CliTest(unittest.TestCase):
    def test_simulate_all_pass_writes_report_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = str(Path(tmp) / "sim-report")
            code = main(["--target", "windows", "--simulate-all-pass",
                         "--out", out])
            self.assertEqual(code, 1)  # simulated = eligible kabhi nahi
            report = json.loads(
                Path(out + ".json").read_text(encoding="utf-8"))
            self.assertTrue(report["simulated"])
            self.assertEqual(report["label"]["after"], "untested")
            self.assertIn("SIMULATED",
                          Path(out + ".md").read_text(encoding="utf-8"))

    def test_windows_target_on_this_machine_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = str(Path(tmp) / "win-report")
            code = main(["--target", "windows", "--out", out])
            # Asli Windows ho to bhi bina flags ke critical skip rahenge.
            self.assertEqual(code, 1)
            report = json.loads(
                Path(out + ".json").read_text(encoding="utf-8"))
            self.assertEqual(report["target"], "windows")
            self.assertFalse(report["label"]["eligible"])


if __name__ == "__main__":
    unittest.main()
