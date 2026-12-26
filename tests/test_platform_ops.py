"""Tests for sarix.platform_ops (Wave 2, Lane 3).

Run from ~/workspace/sarix:
    python3 -m unittest tests.test_platform_ops -v

Sach ki seema: build machine headless Linux hai. Windows/macOS adapter
yahan sirf import-safety + saaf-unavailable ke liye test hote hain;
unki asli GUI kabhi test nahi hui (label: untested).
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sarix.platform_ops import (
    LinuxPlatformOperator,
    MacOSAXOperator,
    Operator,
    WindowsUIAOperator,
    check_contract,
    detect_capabilities,
    get_operator,
)

ROOT = Path(__file__).resolve().parent.parent


class MockOperator(Operator):
    """Contract probe: canned data, koi asli screen nahi."""

    platform_name = "mock"
    tested_status = "tested"
    tested_note = "mock -- sirf contract test ke liye"

    def __init__(self):
        self.calls = []

    def available(self):
        return True, "mock hamesha available"

    def list_windows(self):
        self.calls.append("list_windows")
        return {"ok": True, "error": None, "windows": [{
            "id": "w1", "title": "Mock Window", "app": "MockApp",
            "pid": 123, "bounds": {"x": 0, "y": 0, "width": 800,
                                    "height": 600},
            "focused": True,
        }]}

    def focus(self, window_id):
        self.calls.append(("focus", window_id))
        if window_id == "w1":
            return {"ok": True, "error": None}
        return {"ok": False, "error": f"window nahi mili: {window_id!r}"}

    def click(self, x, y):
        self.calls.append(("click", x, y))
        return {"ok": True, "error": None}

    def type(self, text):
        self.calls.append(("type", text))
        return {"ok": True, "error": None}

    def read_tree(self, window_id=None, max_depth=6):
        self.calls.append(("read_tree", window_id, max_depth))
        return {"ok": True, "error": None, "tree": {
            "role": "window", "name": "Mock Window", "bounds": None,
            "children": [{"role": "button", "name": "OK",
                          "bounds": None, "children": []}],
        }}


class ImportSafetyTest(unittest.TestCase):
    def test_import_does_not_pull_optional_gui_packages(self):
        # Fresh interpreter: module import ke baad koi optional GUI
        # package sys.modules me nahi hona chahiye.
        code = (
            "import sys; import sarix.platform_ops; "
            "bad = [m for m in ('pywinauto', 'comtypes', 'Quartz', "
            "'AppKit', 'ApplicationServices', 'pyatspi') "
            "if m in sys.modules]; "
            "print('LEAKED:' + ','.join(bad) if bad else 'CLEAN')"
        )
        proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "CLEAN")

    def test_all_adapters_constructible_on_this_machine(self):
        for cls in (LinuxPlatformOperator, WindowsUIAOperator,
                    MacOSAXOperator):
            op = cls()
            self.assertIsInstance(op, Operator)
            ok, reason = op.available()
            self.assertIsInstance(ok, bool)
            self.assertTrue(reason)  # wajah hamesha saaf, khaali nahi

    def test_tested_labels_are_honest(self):
        self.assertEqual(WindowsUIAOperator.tested_status, "untested")
        self.assertEqual(MacOSAXOperator.tested_status, "untested")
        self.assertEqual(LinuxPlatformOperator.tested_status,
                         "partially-tested")
        for cls in (LinuxPlatformOperator, WindowsUIAOperator,
                    MacOSAXOperator):
            self.assertTrue(cls.tested_note)


class UnavailableAdapterTest(unittest.TestCase):
    """Is (Linux) machine par Windows/macOS adapter: crash nahi,
    har method ok=False + saaf wajah."""

    @unittest.skipUnless(sys.platform.startswith("linux"),
                         "yeh jaanch Linux machine ke liye hai")
    def test_windows_and_macos_unavailable_on_linux(self):
        for op in (WindowsUIAOperator(), MacOSAXOperator()):
            ok, reason = op.available()
            self.assertFalse(ok)
            self.assertIn("linux", reason)
            listed = op.list_windows()
            self.assertFalse(listed["ok"])
            self.assertEqual(listed["windows"], [])
            self.assertTrue(listed["error"])
            self.assertFalse(op.focus("1")["ok"])
            self.assertFalse(op.click(10, 10)["ok"])
            self.assertFalse(op.type("hello")["ok"])
            tree = op.read_tree()
            self.assertFalse(tree["ok"])
            self.assertIsNone(tree["tree"])

    def test_bad_arguments_rejected_before_availability(self):
        for op in (LinuxPlatformOperator(), WindowsUIAOperator(),
                   MacOSAXOperator()):
            self.assertFalse(op.click(-1, 5)["ok"])
            self.assertFalse(op.click("x", 5)["ok"])
            self.assertFalse(op.click(True, 5)["ok"])
            self.assertFalse(op.type("")["ok"])
            self.assertFalse(op.type(123)["ok"])
            self.assertFalse(op.focus(None)["ok"])
            self.assertFalse(op.focus("  ")["ok"])
            for result in (op.click(-1, 5), op.type(""), op.focus(None)):
                self.assertTrue(result["error"])


class CapabilityReportTest(unittest.TestCase):
    def test_report_shape_and_truth(self):
        caps = detect_capabilities()
        self.assertEqual(caps["platform"], sys.platform)
        self.assertIn(caps["display_server"], (None, "x11", "wayland"))
        self.assertEqual(set(caps["adapters"]),
                         {"linux", "windows", "macos"})
        self.assertEqual(caps["adapters"]["windows"]["tested_status"],
                         "untested")
        self.assertEqual(caps["adapters"]["macos"]["tested_status"],
                         "untested")
        self.assertEqual(caps["adapters"]["linux"]["tested_status"],
                         "partially-tested")
        for info in caps["adapters"].values():
            self.assertTrue(info["reason"])
        # current_gui_operator sirf tab, jab koi adapter sach me available.
        if caps["current_gui_operator"] is not None:
            self.assertTrue(
                caps["adapters"][caps["current_gui_operator"]]["available"])

    @unittest.skipUnless(sys.platform.startswith("linux"),
                         "yeh jaanch Linux machine ke liye hai")
    def test_linux_truth_on_this_machine(self):
        caps = detect_capabilities()
        self.assertFalse(caps["adapters"]["windows"]["available"])
        self.assertFalse(caps["adapters"]["macos"]["available"])
        # Headless ho ya X11+xdotool ho -- report available() se mile.
        ok, _ = LinuxPlatformOperator().available()
        self.assertEqual(caps["adapters"]["linux"]["available"], ok)
        if not ok:
            self.assertIsNone(caps["current_gui_operator"])


class LinuxFileBridgeTest(unittest.TestCase):
    """Linux adapter maujooda linux_op se juda hai (Wave 1 tested half)."""

    def test_execute_passthrough_to_linux_op(self):
        with tempfile.TemporaryDirectory() as tmp:
            op = LinuxPlatformOperator(tmp)
            self.assertIsNotNone(op.files)
            wrote = op.execute({"kind": "file_write",
                                "params": {"path": "note.txt",
                                           "content": "sarix"},
                                "description": "test"})
            self.assertTrue(wrote["ok"], wrote)
            read = op.execute({"kind": "file_read",
                               "params": {"path": "note.txt"},
                               "description": "test"})
            self.assertTrue(read["ok"], read)
            self.assertEqual(read["data"]["content"], "sarix")
            # Sandbox jail ab bhi linux_op hi sambhalta hai.
            escape = op.execute({"kind": "file_read",
                                 "params": {"path": "../secret.txt"},
                                 "description": "test"})
            self.assertFalse(escape["ok"])

    def test_no_sandbox_means_file_half_off_not_crash(self):
        op = LinuxPlatformOperator()
        self.assertIsNone(op.files)
        result = op.execute({"kind": "file_list", "params": {},
                             "description": "test"})
        self.assertFalse(result["ok"])
        self.assertTrue(result["error"])


class ContractTest(unittest.TestCase):
    def test_mock_adapter_satisfies_contract(self):
        mock = MockOperator()
        self.assertEqual(check_contract(mock), [])
        self.assertIn("list_windows", mock.calls)

    def test_mock_window_and_tree_shapes(self):
        mock = MockOperator()
        win = mock.list_windows()["windows"][0]
        for key in ("id", "title", "app", "pid", "bounds", "focused"):
            self.assertIn(key, win)
        tree = mock.read_tree("w1")["tree"]
        self.assertEqual(tree["children"][0]["role"], "button")
        self.assertTrue(mock.focus("w1")["ok"])
        self.assertFalse(mock.focus("nope")["ok"])

    def test_unavailable_adapters_satisfy_contract_shapes(self):
        # check_contract asli click/type bhejta hai -- sirf unavailable
        # adapter par chalao (yahan Windows/macOS, Linux par).
        if not sys.platform.startswith("linux"):
            self.skipTest("sirf Linux par dono foreign adapter unavailable")
        self.assertEqual(check_contract(WindowsUIAOperator()), [])
        self.assertEqual(check_contract(MacOSAXOperator()), [])

    def test_broken_adapter_is_caught(self):
        class Broken(MockOperator):
            def list_windows(self):
                return {"ok": True, "error": None}  # windows key gayab

        problems = check_contract(Broken())
        self.assertTrue(any("windows" in p for p in problems), problems)


class FactoryTest(unittest.TestCase):
    def test_get_operator_matches_platform(self):
        with tempfile.TemporaryDirectory() as tmp:
            op = get_operator(tmp)
            expected = {"linux": "linux", "win32": "windows",
                        "darwin": "macos"}
            key = ("linux" if sys.platform.startswith("linux")
                   else sys.platform)
            if key in expected:
                self.assertEqual(op.platform_name, expected[key])
            self.assertIsInstance(op, Operator)


if __name__ == "__main__":
    unittest.main()
