"""Lane 8 test: overlay UI server (ephemeral port, thread me)."""

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from sarix import ui_server


class TestUiServer(unittest.TestCase):
    def setUp(self):
        # Asli sandbox/killswitch ko test me mat chhuo — temp jagah use karo.
        self._tmp = tempfile.TemporaryDirectory()
        self._old_sandbox = ui_server._SANDBOX_DIR
        self._old_kill = ui_server._KILLSWITCH_PATH
        ui_server._SANDBOX_DIR = Path(self._tmp.name)
        ui_server._KILLSWITCH_PATH = Path(self._tmp.name) / ".killswitch"
        ui_server._set_stopped(False)

        self.server = ui_server.make_server(port=0)  # ephemeral port
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        ui_server._set_stopped(False)
        ui_server._SANDBOX_DIR = self._old_sandbox
        ui_server._KILLSWITCH_PATH = self._old_kill
        self._tmp.cleanup()

    # -- helpers ---------------------------------------------------------
    def _get(self, path):
        with urllib.request.urlopen(
            f"http://127.0.0.1:{self.port}{path}", timeout=10
        ) as resp:
            return resp.status, resp.read().decode("utf-8")

    def _post(self, path, payload):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    # -- tests -----------------------------------------------------------
    def test_health(self):
        status, body = self._get("/api/health")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertIs(data["ok"], True)
        self.assertEqual(data["app"], "Sarix")

    def test_overlay_html(self):
        status, html = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("Sarix", html)
        self.assertIn("Rule Every", html)
        self.assertIn("#BFFF3C", html)          # acid lime accent
        self.assertIn("Kill switch", html)
        self.assertIn("Demo replay", html)       # bina server demo mode
        self.assertIn("DEMO_STEPS", html)
        # Koi external CDN/font/image nahi — sab inline.
        self.assertNotIn("<script src", html)
        self.assertNotIn("<link", html)
        self.assertNotIn('src="http', html)
        self.assertNotIn('href="http', html)

    def test_do_unknown_task_sachha_jawab(self):
        status, data = self._post(
            "/api/do", {"task": "xyzzy plugh frobnicate 12345"}
        )
        self.assertEqual(status, 200)
        # Unknown task ya core-missing — dono me ok jhootha True nahi hoga,
        # aur wajah error/summary me sach ke saath hogi.
        self.assertIs(data["ok"], False)
        self.assertTrue(data.get("error") or data.get("summary"))

    def test_do_empty_task_rejected(self):
        status, data = self._post("/api/do", {"task": "   "})
        self.assertEqual(status, 400)
        self.assertIs(data["ok"], False)

    def test_stop_trips_and_blocks_do(self):
        status, data = self._post("/api/stop", {})
        self.assertEqual(status, 200)
        self.assertIs(data["ok"], True)
        self.assertIs(data["stopped"], True)

        status, data = self._post("/api/do", {"task": "report file dhundho"})
        self.assertEqual(status, 200)
        self.assertIs(data["ok"], False)
        self.assertIn("kill", (data.get("error") or "").lower())

    def test_unknown_route_404(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/nahi-hai")
        self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
