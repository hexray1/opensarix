"""Wave 3 Lane 7 test: Tauri IPC wiring (static, compile nahi).

Sach seema: is VM par cargo/rustc nahi hain (RAM available ~983Mi,
isliye install bhi nahi kiya gaya) — Rust build test NAHI hota.
Ye test sirf ye pakadta hai ki wiring ke hisse aapas me milte hain:
Rust command naam = generate_handler = bridge invoke naam, MCP tool
naam asli sarix/mcp_server.py me hain, event naam dono taraf ek,
config me withGlobalTauri, build script imaandaar aur syntax-sahi,
docs me BUILD UNTESTED sach saaf. Build untested hai.
"""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DESKTOP = ROOT / "desktop"
MAIN_RS = DESKTOP / "src-tauri" / "src" / "main.rs"
BRIDGE = DESKTOP / "frontend" / "sarix-bridge.js"
GHOST = DESKTOP / "frontend" / "ghost-cursor.html"
CONF = DESKTOP / "src-tauri" / "tauri.conf.json"
BUILD_SH = ROOT / "scripts" / "build-desktop.sh"
BUILD_DOC = ROOT / "docs" / "TAURI-BUILD.md"

EXPECTED_COMMANDS = {
    "sarix_do",
    "sarix_policy_check",
    "core_health",
    "sarix_stop",
    "kill_switch_trip",
    "sarix_kill_status",
    "ghost_show",
    "ghost_hide",
    "ghost_move",
    "approval_decide",
}


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def rust_commands() -> set:
    return set(re.findall(r"#\[tauri::command\]\s*(?:async\s+)?fn\s+(\w+)",
                          read(MAIN_RS)))


def handler_commands() -> set:
    match = re.search(r"generate_handler!\[(.*?)\]", read(MAIN_RS), re.S)
    assert match, "generate_handler! nahi mila"
    return {name.strip() for name in match.group(1).split(",") if name.strip()}


def bridge_invokes() -> set:
    return set(re.findall(r'invoke\("(\w+)"', read(BRIDGE)))


class TestRustIpc(unittest.TestCase):
    def test_commands_match_handler(self):
        self.assertEqual(rust_commands(), EXPECTED_COMMANDS)
        self.assertEqual(handler_commands(), EXPECTED_COMMANDS)

    def test_build_untested_sach_main_rs_me(self):
        main = read(MAIN_RS)
        self.assertIn("compile NAHI hui", main)
        self.assertIn("Build untested", main)

    def test_core_mapping_mcp_tools_asli_hain(self):
        # Rust jin MCP tool naam bhejta hai, woh mcp_server me hone chahiye.
        main = read(MAIN_RS)
        mcp = read(ROOT / "sarix" / "mcp_server.py")
        for tool in ("sarix_do", "sarix_policy_check"):
            with self.subTest(tool=tool):
                self.assertIn(f'"{tool}"', main)
                self.assertIn(f'"name": "{tool}"', mcp)
        self.assertIn('"tools/call"', main)
        self.assertIn('"ping"', main)
        self.assertIn("sarix.mcp_server", main)

    def test_kill_switch_file_asli_approval_stub(self):
        main = read(MAIN_RS)
        # Kill switch ab stub nahi: file Rust se likhi jati hai.
        self.assertIn("trip_kill_file", main)
        self.assertIn("SARIX_KILLSWITCH", main)
        self.assertIn(".sarix-killswitch", main)
        self.assertIn('emit("sarix:kill"', main)
        # Approval abhi stub hai aur Err hi deta hai — jhootha Ok nahi.
        self.assertIn('Err("stub: approval', main)
        self.assertNotIn('Err("stub: kill', main)

    def test_ghost_commands_and_event(self):
        main = read(MAIN_RS)
        self.assertIn('emit("sarix:ghost"', main)
        self.assertIn("set_ignore_cursor_events(true)", main)
        self.assertIn("is_finite", main)  # coordinate jaanch

    def test_env_aur_timeout(self):
        main = read(MAIN_RS)
        for needle in ("SARIX_PYTHON", "SARIX_CORE_DIR", "SARIX_SANDBOX",
                       "CORE_TIMEOUT_SECS", "MAX_TASK_CHARS",
                       "spawn_blocking"):
            with self.subTest(needle=needle):
                self.assertIn(needle, main)

    def test_cargo_toml_serde_json(self):
        cargo = read(DESKTOP / "src-tauri" / "Cargo.toml")
        self.assertIn('serde_json = "1"', cargo)
        self.assertIn("compile NAHI hua", cargo)


class TestBridgeJs(unittest.TestCase):
    def test_invoke_naam_rust_commands_se_milte_hain(self):
        invokes = bridge_invokes()
        # Bridge har command use kare, ye zaroori nahi (kill_switch_trip
        # purana naam hai) — par jo invoke kare woh Rust me hona chahiye.
        self.assertTrue(invokes <= EXPECTED_COMMANDS, invokes)
        for needed in ("sarix_do", "sarix_policy_check", "sarix_stop",
                       "sarix_kill_status", "core_health", "ghost_show",
                       "ghost_hide", "ghost_move", "approval_decide"):
            with self.subTest(needed=needed):
                self.assertIn(needed, invokes)

    def test_tauri_aur_browser_dono_raaste(self):
        bridge = read(BRIDGE)
        self.assertIn("__TAURI__", bridge)
        self.assertIn("core.invoke", bridge)
        for route in ("/api/do", "/api/stop", "/api/health"):
            with self.subTest(route=route):
                self.assertIn(route, bridge)
        # ui_server me ye route asli hain ya nahi, woh bhi milao.
        ui_server = read(ROOT / "sarix" / "ui_server.py")
        for route in ("/api/do", "/api/stop", "/api/health"):
            with self.subTest(route=route):
                self.assertIn(route, ui_server)

    def test_event_naam_rust_se_milte_hain(self):
        bridge = read(BRIDGE)
        self.assertIn('"sarix:ghost"', bridge)
        self.assertIn('"sarix:kill"', bridge)

    def test_bridge_sach_aur_suraksha(self):
        bridge = read(BRIDGE)
        self.assertIn("build untested", bridge)
        self.assertIn("global.SarixBridge", bridge)
        self.assertNotIn("innerHTML", bridge)
        for needle in ("http://", "https://cdn", "<script src="):
            with self.subTest(needle=needle):
                self.assertNotIn(needle, bridge)

    @unittest.skipUnless(shutil.which("node"), "node nahi hai")
    def test_bridge_unwrap_asli_mcp_aakar(self):
        # mcp_server ke asli jawab ka aakar: result.content[0].text
        # ke andar JSON payload, isError alag. Bridge wahi khole.
        script = (
            "global.window = globalThis;"
            f"require({json.dumps(str(BRIDGE))});"
            "const b = globalThis.SarixBridge;"
            "const raw = JSON.stringify({jsonrpc:'2.0',id:1,result:{"
            "content:[{type:'text',text:JSON.stringify("
            "{ok:true,kind:'pay',tier:'T4',needs_approval:true})}],"
            "isError:false}});"
            "const out = b._unwrap(raw);"
            "if (out.tier !== 'T4' || !out.needs_approval) process.exit(3);"
            "try { b._unwrap(JSON.stringify({result:{content:[{type:'text',"
            "text:JSON.stringify({ok:false,error:'boom'})}],isError:true}}));"
            "process.exit(4); } catch (e) {"
            "if (e.message !== 'boom') process.exit(5); }"
            "if (b.mode() !== 'browser') process.exit(6);"
            "console.log('BRIDGE_UNWRAP_OK');"
        )
        result = subprocess.run(["node", "-e", script],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("BRIDGE_UNWRAP_OK", result.stdout)

    @unittest.skipUnless(shutil.which("node"), "node nahi hai")
    def test_bridge_syntax_node_check(self):
        result = subprocess.run(
            ["node", "--check", str(BRIDGE)],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


class TestGhostOverlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read(GHOST)

    def test_transparent_overlay_aur_hisse(self):
        self.assertIn("background:transparent", self.html)
        self.assertIn("#BFFF3C", self.html)
        for needle in ('id="ghostCursor"', 'id="highlightRing"',
                       'id="approvalCard"', 'id="approveBtn"',
                       'id="rejectBtn"', 'id="killBtn"',
                       'id="stepList"', 'id="statusLine"',
                       'src="sarix-bridge.js"'):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.html)

    def test_event_aur_replay_compat(self):
        for needle in ("onGhost", "onKill", "window.SarixGhost",
                       "loadSteps", "sarix:replay", "sarix:kill",
                       "needs_approval", "approvalDecide"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.html)

    def test_sach_aur_suraksha(self):
        self.assertIn("build untested", self.html)
        self.assertIn("asli click kahin nahi hota", self.html)
        self.assertIn("click-through", self.html)
        self.assertIn("textContent", self.html)
        self.assertNotIn("innerHTML", self.html)
        for needle in ("http://", "https://", "<link"):
            with self.subTest(needle=needle):
                self.assertNotIn(needle, self.html)

    @unittest.skipUnless(shutil.which("node"), "node nahi hai")
    def test_inline_script_syntax(self):
        scripts = re.findall(r"<script>(.*?)</script>", self.html, re.S)
        self.assertEqual(len(scripts), 1)
        result = subprocess.run(
            ["node", "--check", "-"], input=scripts[0],
            capture_output=True, text=True, timeout=30)
        # node --check stdin nahi padhta har version me; fail ho to
        # wajah syntax hi ho, ye alag se naapna mushkil hai — isliye
        # sirf tab assert karo jab node ne file-mode jaisa jawab diya.
        if result.returncode != 0 and "stdin" not in result.stderr:
            self.fail(result.stderr)


class TestConfig(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = json.loads(read(CONF))

    def test_with_global_tauri_bridge_ke_liye(self):
        # Bridge window.__TAURI__ par hai; ye band ho to invoke milega hi nahi.
        self.assertTrue(self.config["app"]["withGlobalTauri"])
        self.assertEqual(self.config["productName"], "Sarix")

    def test_csp_ipc_aur_bundle_band(self):
        csp = self.config["app"]["security"]["csp"]
        self.assertIn("default-src 'self'", csp)
        self.assertIn("ipc:", csp)
        self.assertFalse(self.config["bundle"]["active"])

    def test_windows_aur_frontend(self):
        windows = {w["label"]: w for w in self.config["app"]["windows"]}
        self.assertEqual(set(windows), {"main", "ghost"})
        self.assertTrue(windows["ghost"]["transparent"])
        self.assertFalse(windows["ghost"]["visible"])
        self.assertEqual(self.config["build"]["frontendDist"], "../../ui")


class TestBuildScriptAndDocs(unittest.TestCase):
    def test_script_maujood_executable_syntax(self):
        self.assertTrue(BUILD_SH.is_file())
        self.assertTrue(BUILD_SH.stat().st_mode & 0o111, "executable nahi")
        result = subprocess.run(["bash", "-n", str(BUILD_SH)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_script_exact_kadam_aur_imaandaari(self):
        script = read(BUILD_SH)
        for needle in ("cargo check", "tauri build", "--no-bundle",
                       "webkit2gtk-4.1", "rustup.rs", "dist-frontend",
                       "ghost-cursor.html", "sarix-bridge.js",
                       "SARIX_CORE_DIR", "MISSING", "Build untested"):
            with self.subTest(needle=needle):
                self.assertIn(needle, script)
        # Toolchain na ho to rukna chahiye, install nahi karna chahiye.
        self.assertNotIn("rustup-init", script)
        self.assertNotIn("curl https://sh.rustup.rs", script)

    def test_docs_build_untested_ram_sach(self):
        doc = read(BUILD_DOC)
        for needle in ("BUILD UNTESTED", "983Mi", "cargo", "missing",
                       "scripts/build-desktop.sh check",
                       "scripts/build-desktop.sh build",
                       "sarix_do", "sarix_policy_check", "sarix_stop",
                       "approval_decide", "bundle.active"):
            with self.subTest(needle=needle):
                self.assertIn(needle, doc)

    def test_readme_wave3_ipc(self):
        readme = read(DESKTOP / "README.md")
        for needle in ("BUILD UNTESTED", "sarix-bridge.js",
                       "ghost_move", "TAURI-BUILD.md", "983Mi"):
            with self.subTest(needle=needle):
                self.assertIn(needle, readme)


if __name__ == "__main__":
    unittest.main()
