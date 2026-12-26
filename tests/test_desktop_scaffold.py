"""Lane 11 test: Tauri desktop scaffold + ghost cursor demo.

Sach seema: is VM par cargo/rustc nahi hain, isliye Rust build test NAHI
hota — sirf config JSON valid, scaffold files maujood, aur ghost HTML ke
zaroori hisse verify hote hain. Build untested hai, README me saaf likha hai.
"""

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DESKTOP = ROOT / "desktop"
SRC_TAURI = DESKTOP / "src-tauri"
GHOST = ROOT / "ui" / "ghost-cursor.html"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestScaffoldFiles(unittest.TestCase):
    def test_scaffold_files_exist(self):
        expected = [
            DESKTOP / "README.md",
            DESKTOP / "package.json",
            SRC_TAURI / "tauri.conf.json",
            SRC_TAURI / "Cargo.toml",
            SRC_TAURI / "build.rs",
            SRC_TAURI / "src" / "main.rs",
            SRC_TAURI / "capabilities" / "default.json",
            GHOST,
        ]
        for path in expected:
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertTrue(path.is_file(), f"missing: {path}")
                self.assertGreater(path.stat().st_size, 0, f"empty: {path}")


class TestTauriConfig(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = json.loads(read(SRC_TAURI / "tauri.conf.json"))

    def test_config_is_tauri2_and_named_sarix(self):
        self.assertIn("schema.tauri.app/config/2", self.config["$schema"])
        self.assertEqual(self.config["productName"], "Sarix")
        self.assertTrue(self.config["identifier"])
        self.assertTrue(self.config["version"])

    def test_frontend_dist_points_at_real_ui_folder(self):
        dist = self.config["build"]["frontendDist"]
        resolved = (SRC_TAURI / dist).resolve()
        self.assertEqual(resolved, (ROOT / "ui").resolve())
        self.assertTrue((resolved / "overlay.html").is_file())
        self.assertTrue((resolved / "ghost-cursor.html").is_file())

    def test_dev_url_matches_python_ui_server(self):
        self.assertEqual(self.config["build"]["devUrl"], "http://127.0.0.1:8765")

    def test_main_and_ghost_windows(self):
        windows = {w["label"]: w for w in self.config["app"]["windows"]}
        self.assertEqual(set(windows), {"main", "ghost"})
        self.assertEqual(windows["main"]["url"], "overlay.html")
        ghost = windows["ghost"]
        self.assertEqual(ghost["url"], "ghost-cursor.html")
        self.assertTrue(ghost["transparent"])
        self.assertTrue(ghost["alwaysOnTop"])
        self.assertFalse(ghost["decorations"])
        self.assertFalse(ghost["visible"])  # shuru me hidden, sach README me hai

    def test_csp_present_and_bundle_honestly_off(self):
        csp = self.config["app"]["security"]["csp"]
        self.assertIn("default-src 'self'", csp)
        # Icons/signing nahi hai — bundle band rehna hi sach hai.
        self.assertFalse(self.config["bundle"]["active"])

    def test_capabilities_minimum_and_matching_windows(self):
        caps = json.loads(read(SRC_TAURI / "capabilities" / "default.json"))
        self.assertEqual(set(caps["windows"]), {"main", "ghost"})
        self.assertEqual(caps["permissions"], ["core:default"])

    def test_package_json_tauri_cli(self):
        pkg = json.loads(read(DESKTOP / "package.json"))
        self.assertIn("@tauri-apps/cli", pkg["devDependencies"])
        self.assertIn("tauri dev", pkg["scripts"]["dev"])
        self.assertIn("tauri build", pkg["scripts"]["build"])


class TestRustStub(unittest.TestCase):
    def test_cargo_toml_tauri2(self):
        cargo = read(SRC_TAURI / "Cargo.toml")
        self.assertIn('name = "sarix-desktop"', cargo)
        self.assertIn('tauri = { version = "2"', cargo)
        self.assertIn('tauri-build = { version = "2"', cargo)
        self.assertIn("custom-protocol", cargo)

    def test_build_rs(self):
        self.assertIn("tauri_build::build()", read(SRC_TAURI / "build.rs"))

    def test_main_rs_stub_is_honest(self):
        main = read(SRC_TAURI / "src" / "main.rs")
        self.assertIn("tauri::generate_context!()", main)
        self.assertIn("set_ignore_cursor_events(true)", main)
        self.assertIn("kill_switch_trip", main)
        self.assertIn("approval_decide", main)
        # Stub jhootha Ok nahi de sakta — Err hi sach hai.
        self.assertIn('Err("stub:', main)
        self.assertIn("compile NAHI hui", main)


class TestDesktopReadme(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.readme = read(DESKTOP / "README.md")

    def test_build_untested_sach_saaf(self):
        self.assertIn("BUILD UNTESTED", self.readme)
        self.assertIn("cargo", self.readme)
        self.assertIn("missing", self.readme)
        self.assertIn("rustc", self.readme)

    def test_build_steps_and_seema(self):
        for needle in ("rustup", "npm install", "npm run dev",
                       "python3 -m sarix.ui_server 8765",
                       "bundle.active", "placeholder"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.readme)


class TestGhostCursorHtml(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read(GHOST)

    def test_self_contained_no_cdn(self):
        self.assertTrue(self.html.lstrip().lower().startswith("<!doctype html>"))
        for needle in ("http://", "https://", "<link", "src=\"//"):
            with self.subTest(needle=needle):
                self.assertNotIn(needle, self.html)

    def test_kaala_acid_lime(self):
        self.assertIn("#BFFF3C", self.html)
        self.assertIn("--bg:#050505", self.html)

    def test_zaroori_hisse(self):
        for needle in ('id="ghostCursor"', 'id="highlightRing"',
                       'id="approvalCard"', 'id="approveBtn"',
                       'id="rejectBtn"', 'id="killBtn"',
                       'id="jsonInput"', 'id="stepList"',
                       'id="playBtn"', 'id="pauseBtn"', 'id="replayBtn"'):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.html)

    def test_approval_mock_and_kill_sach(self):
        self.assertIn("approval card mock hai", self.html)
        self.assertIn("Kill switch tripped", self.html)
        for kind in ("mail_send", "file_delete", "pay"):
            with self.subTest(kind=kind):
                self.assertIn(kind, self.html)

    def test_replay_json_jodne_ke_raaste(self):
        self.assertIn("window.SarixGhost", self.html)
        self.assertIn("loadSteps", self.html)
        self.assertIn("sarix:replay", self.html)
        self.assertIn("sarix:kill", self.html)
        self.assertIn("needs_approval", self.html)

    def test_user_json_textcontent_se_safe(self):
        # User JSON innerHTML se render nahi hona chahiye.
        self.assertIn("textContent", self.html)
        self.assertNotIn("innerHTML", self.html)

    def test_demo_sach_likha_hai(self):
        self.assertIn("asli click kahin nahi hota", self.html)
        self.assertIn("build abhi untested hai", self.html)


if __name__ == "__main__":
    unittest.main()
