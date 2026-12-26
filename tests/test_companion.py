"""Lane 4 (Wave 2) test: Android/phone companion.

Asli HTTP request server thread par (ephemeral port). Token fake hai,
killswitch/audit test ke temp sandbox path par hain — asli state file
kabhi nahi chhuti. Asli phone par test is file se nahi hota; woh seema
report me saaf likhi hai.
"""

import http.client
import io
import json
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from sarix import companion
from sarix.audit import AuditLog
from sarix.killswitch import KillSwitch

FAKE_TOKEN = "test-fake-token-0123456789abcdef"  # fake hai, asli secret nahi


class CompanionFixture(unittest.TestCase):
    """Har test ko apna server + temp sandbox (state leak nahi)."""

    max_auth_failures = 20
    on_decision = None

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.kill_path = root / "sandbox" / ".sarix-killswitch"
        self.audit_path = root / "sandbox" / "audit.jsonl"
        self.server = companion.make_server(
            host="127.0.0.1", port=0,
            token=FAKE_TOKEN, environ={},
            sandbox_dir=root / "sandbox",
            killswitch_path=self.kill_path,
            audit_path=self.audit_path,
            on_decision=self.on_decision,
            max_auth_failures=self.max_auth_failures,
        )
        self.server.start()
        self.port = self.server.port

    def tearDown(self):
        self.server.shutdown()
        self._tmp.cleanup()

    def req(self, method, path, body=None, token=FAKE_TOKEN, headers=None,
            raw=None, content_type="application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = dict(headers or {})
        if token is not None:
            hdrs.setdefault("Authorization", f"Bearer {token}")
        payload = raw
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", content_type)
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        try:
            parsed = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            parsed = data.decode("utf-8", errors="replace")
        return resp.status, parsed, dict(resp.getheaders())

    def audit_events(self):
        return [entry["event"] for entry in AuditLog(str(self.audit_path)).entries()]


class TestShellAndAuth(CompanionFixture):
    def test_shell_bina_token_khulta_hai_par_data_nahi(self):
        status, html, headers = self.req("GET", "/", token=None)
        self.assertEqual(status, 200)
        self.assertIn("Sarix", html)
        self.assertIn("#BFFF3C", html)               # acid lime
        self.assertIn('name="viewport"', html)       # mobile-first
        self.assertIn("Kill switch", html)
        self.assertIn("Approval", html)
        self.assertIn("Voice / text command", html)
        self.assertIn("Mic browser ka speech service", html)  # privacy warning
        self.assertIn("sessionStorage", html)        # token sirf session me
        self.assertNotIn("localStorage", html)
        self.assertNotIn("innerHTML", html)          # XSS: sirf textContent
        self.assertNotIn("<script src", html)        # koi external CDN nahi
        self.assertNotIn("<link", html)
        self.assertNotIn('src="http', html)
        self.assertNotIn('href="http', html)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertIn("frame-ancestors 'none'",
                      headers.get("Content-Security-Policy", ""))

    def test_api_bina_token_401(self):
        for method, path, body in [
            ("GET", "/api/status", None),
            ("GET", "/api/health", None),
            ("GET", "/api/approvals", None),
            ("POST", "/api/approvals", {"title": "x"}),
            ("POST", "/api/command", {"text": "report file dhundho"}),
            ("POST", "/api/killswitch/trip", {}),
            ("POST", "/api/killswitch/reset", {"confirm": True}),
            ("GET", "/api/koi-route-nahi", None),  # unknown bhi pehle 401
        ]:
            status, data, headers = self.req(method, path, body, token=None)
            self.assertEqual(status, 401, f"{method} {path}")
            self.assertIs(data["ok"], False)
            self.assertIn("Bearer", headers.get("WWW-Authenticate", ""))
        # Bina token kill switch trip nahi hua hoga.
        self.assertFalse(KillSwitch(str(self.kill_path)).tripped())

    def test_galat_token_401_query_token_bhi_401(self):
        status, _data, _h = self.req("GET", "/api/status", token="galat-token-0123456789")
        self.assertEqual(status, 401)
        # Query string token jaan-bujh kar support nahi (history/log leak).
        status, _data, _h = self.req("GET", f"/api/status?token={FAKE_TOKEN}", token=None)
        self.assertEqual(status, 401)

    def test_sahi_token_status_aur_x_header(self):
        status, data, _h = self.req("GET", "/api/status")
        self.assertEqual(status, 200)
        self.assertIs(data["ok"], True)
        self.assertEqual(data["app"], "Sarix")
        self.assertIs(data["killswitch_tripped"], False)
        self.assertEqual(data["pending_approvals"], 0)
        self.assertIs(data["lan_exposed"], False)
        self.assertIs(data["audit"]["available"], True)
        self.assertIs(data["audit"]["ok"], True)
        # Token jawab me kabhi nahi.
        self.assertNotIn(FAKE_TOKEN, json.dumps(data))

        status, data, _h = self.req(
            "GET", "/api/health", token=None,
            headers={"X-Sarix-Token": FAKE_TOKEN})
        self.assertEqual(status, 200)
        self.assertIs(data["companion"], True)

    def test_dns_rebinding_host_403(self):
        status, _data, _h = self.req(
            "GET", "/api/status", headers={"Host": "evil.example.com"})
        self.assertEqual(status, 403)

    def test_unknown_route_404_method_405_token_ke_saath(self):
        status, _d, _h = self.req("GET", "/api/koi-route-nahi")
        self.assertEqual(status, 404)
        status, _d, _h = self.req("DELETE", "/api/status")
        self.assertEqual(status, 405)
        status, _d, _h = self.req("GET", "/koi-page-nahi", token=None)
        self.assertEqual(status, 404)

    def test_body_guards(self):
        status, _d, _h = self.req("POST", "/api/command", raw=b"{galat json",
                                  headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        status, _d, _h = self.req("POST", "/api/command", {"text": "ruk"},
                                  content_type="text/plain")
        self.assertEqual(status, 415)
        status, _d, _h = self.req("POST", "/api/command",
                                  raw=b"x" * (64 * 1024 + 1),
                                  headers={"Content-Type": "application/json"})
        self.assertEqual(status, 413)


class TestApprovalFlow(CompanionFixture):
    def _create(self, title="Mail bhejna hai", **extra):
        payload = {"title": title, "description": "Rahul ko report mail",
                   "action": {"kind": "mail_send", "params": {"to": "Rahul"}},
                   "tier": "T2", **extra}
        status, data, _h = self.req("POST", "/api/approvals", payload)
        self.assertEqual(status, 201, data)
        return data["approval"]

    def test_approve_flow_sirf_pending_par(self):
        item = self._create()
        self.assertEqual(item["status"], "pending")
        self.assertTrue(item["expires_at"])

        status, data, _h = self.req("GET", "/api/approvals")
        self.assertEqual(status, 200)
        self.assertEqual([a["id"] for a in data["approvals"]], [item["id"]])

        status, data, _h = self.req("GET", "/api/status")
        self.assertEqual(data["pending_approvals"], 1)

        status, data, _h = self.req("POST", f"/api/approvals/{item['id']}/approve", {})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["approval"]["status"], "approved")
        self.assertIs(data["approval"]["executed"], False)  # companion execute nahi karta
        self.assertTrue(data["approval"]["decided_at"])

        # Doosri baar faisla: approve bhi 409, reject bhi 409.
        for action in ("approve", "reject"):
            status, data, _h = self.req(
                "POST", f"/api/approvals/{item['id']}/{action}", {})
            self.assertEqual(status, 409, action)
            self.assertIs(data["ok"], False)

        status, data, _h = self.req("GET", f"/api/approvals/{item['id']}")
        self.assertEqual(data["approval"]["status"], "approved")

    def test_reject_flow_aur_unknown_404(self):
        item = self._create(title="File delete karni hai", tier="T3")
        status, data, _h = self.req("POST", f"/api/approvals/{item['id']}/reject", {})
        self.assertEqual(status, 200)
        self.assertEqual(data["approval"]["status"], "rejected")

        status, _d, _h = self.req("POST", "/api/approvals/deadbeefdeadbeef/approve", {})
        self.assertEqual(status, 404)
        status, _d, _h = self.req("GET", "/api/approvals/deadbeefdeadbeef")
        self.assertEqual(status, 404)

    def test_create_validation(self):
        for payload in ({"title": "   "}, {"title": "x", "tier": "T9"},
                        {"title": "x", "action": "mail_send"},
                        {"title": "x", "ttl_seconds": 5}):
            status, data, _h = self.req("POST", "/api/approvals", payload)
            self.assertEqual(status, 400, payload)
            self.assertIs(data["ok"], False)

    def test_expire_hua_approval_409(self):
        item = self.server.add_approval("Purani approval", ttl_seconds=60)
        # Samay aage badhao (white-box): expiry peeche kar do.
        stored = self.server.app.approvals._items[item["id"]]
        from datetime import datetime, timedelta, timezone
        stored["_expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        status, data, _h = self.req("POST", f"/api/approvals/{item['id']}/approve", {})
        self.assertEqual(status, 409)
        status, data, _h = self.req("GET", f"/api/approvals/{item['id']}")
        self.assertEqual(data["approval"]["status"], "expired")


class TestDecisionCallback(CompanionFixture):
    def setUp(self):
        self.decisions = []
        self.on_decision = self.decisions.append
        super().setUp()

    def test_callback_faisla_pata_hai(self):
        item = self.server.add_approval("Callback test")
        status, data, _h = self.req("POST", f"/api/approvals/{item['id']}/approve", {})
        self.assertEqual(status, 200)
        self.assertIs(data["approval"]["callback_ok"], True)
        self.assertEqual(len(self.decisions), 1)
        self.assertEqual(self.decisions[0]["status"], "approved")


class TestCallbackFailure(CompanionFixture):
    def setUp(self):
        def boom(_item):
            raise RuntimeError("core callback fail")
        self.on_decision = boom
        super().setUp()

    def test_callback_fail_par_faisla_khada_rehta_hai(self):
        item = self.server.add_approval("Callback fail test")
        status, data, _h = self.req("POST", f"/api/approvals/{item['id']}/reject", {})
        self.assertEqual(status, 200)
        self.assertEqual(data["approval"]["status"], "rejected")
        self.assertIs(data["approval"]["callback_ok"], False)


class TestKillSwitchAndCommand(CompanionFixture):
    def test_trip_reset_sandbox_path_par(self):
        self.assertFalse(self.kill_path.exists())

        status, data, _h = self.req("POST", "/api/killswitch/trip",
                                    {"reason": "test trip"})
        self.assertEqual(status, 200, data)
        self.assertIs(data["killswitch_tripped"], True)
        self.assertIs(data["audit_ok"], True)
        # Asli file-based switch: dusra instance bhi tripped dekhega.
        self.assertTrue(KillSwitch(str(self.kill_path)).tripped())

        status, data, _h = self.req("GET", "/api/status")
        self.assertIs(data["killswitch_tripped"], True)

        # Bina confirm reset nahi hoga.
        status, data, _h = self.req("POST", "/api/killswitch/reset", {})
        self.assertEqual(status, 400)
        self.assertTrue(KillSwitch(str(self.kill_path)).tripped())

        status, data, _h = self.req("POST", "/api/killswitch/reset",
                                    {"confirm": True})
        self.assertEqual(status, 200, data)
        self.assertIs(data["killswitch_tripped"], False)
        self.assertFalse(self.kill_path.exists())

    def test_hinglish_command_intent_result(self):
        status, data, _h = self.req("POST", "/api/command",
                                    {"text": "report file dhundho"})
        self.assertEqual(status, 200, data)
        self.assertIs(data["ok"], True)
        self.assertEqual(data["intent"]["intent"], "file_find")
        self.assertIs(data["executed"], False)  # sirf intent, execution core ka

        status, data, _h = self.req("POST", "/api/command", {"text": "   "})
        self.assertEqual(status, 400)

    def test_stop_command_trip_karta_hai_phir_command_rukta_hai(self):
        status, data, _h = self.req("POST", "/api/command", {"text": "ruk"})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["intent"]["intent"], "stop")
        self.assertIs(data["killswitch_tripped"], True)
        self.assertTrue(KillSwitch(str(self.kill_path)).tripped())

        status, data, _h = self.req("POST", "/api/command",
                                    {"text": "report file dhundho"})
        self.assertEqual(status, 200)
        self.assertIs(data["ok"], False)  # tripped me command nahi chalega
        self.assertEqual(data["intent"]["intent"], "file_find")  # intent phir bhi sach

    def test_audit_entries_aur_token_raw_text_nahi(self):
        secret_word = "zqxwvunique"
        self.req("GET", "/api/status", token="galat-token-0123456789")
        item = self.server.add_approval("Audit test approval", tier="T2")
        self.req("POST", f"/api/approvals/{item['id']}/approve", {})
        self.req("POST", "/api/command",
                 {"text": f"{secret_word} report file dhundho"})
        self.req("POST", "/api/killswitch/trip", {"reason": "audit test"})
        self.req("POST", "/api/killswitch/reset", {"confirm": True})

        verify = AuditLog(str(self.audit_path)).verify()
        self.assertIs(verify["ok"], True, verify)
        names = [event.get("event") for event in self.audit_events()]
        for expected in ("companion_auth_failure", "companion_approval_created",
                         "companion_approval_decided", "companion_command",
                         "companion_killswitch_trip", "companion_killswitch_reset"):
            self.assertIn(expected, names)
        raw_log = self.audit_path.read_text(encoding="utf-8")
        self.assertNotIn(FAKE_TOKEN, raw_log)    # token audit me kabhi nahi
        self.assertNotIn(secret_word, raw_log)   # command raw text bhi nahi

    def test_audit_toota_ho_to_fail_closed_par_trip_phir_bhi(self):
        item = self.server.add_approval("Audit toota test")
        # Chain todo: garbage line jod do.
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with self.audit_path.open("a", encoding="utf-8") as fh:
            fh.write("yeh json nahi hai\n")

        # Faisla fail-closed: 500 aur item pending hi rahega.
        status, data, _h = self.req("POST", f"/api/approvals/{item['id']}/approve", {})
        self.assertEqual(status, 500, data)
        status, data, _h = self.req("GET", f"/api/approvals/{item['id']}")
        self.assertEqual(data["approval"]["status"], "pending")

        # Trip audit fail par bhi hoga (rukna kabhi audit peeche nahi).
        status, data, _h = self.req("POST", "/api/killswitch/trip", {})
        self.assertEqual(status, 200, data)
        self.assertIs(data["killswitch_tripped"], True)
        self.assertIs(data["audit_ok"], False)
        self.assertTrue(KillSwitch(str(self.kill_path)).tripped())

        # Reset fail-closed: audit bina switch nahi khulega.
        status, data, _h = self.req("POST", "/api/killswitch/reset",
                                    {"confirm": True})
        self.assertEqual(status, 500, data)
        self.assertTrue(KillSwitch(str(self.kill_path)).tripped())


class TestRateLimit(CompanionFixture):
    max_auth_failures = 3

    def test_galat_token_rate_limit_429(self):
        for _ in range(3):
            status, _d, _h = self.req("GET", "/api/status",
                                      token="galat-token-0123456789")
            self.assertEqual(status, 401)
        # Limit ke baad sahi token par bhi kuch der 429.
        status, data, headers = self.req("GET", "/api/status")
        self.assertEqual(status, 429)
        self.assertIn("Retry-After", headers)


class TestTokenLoading(unittest.TestCase):
    def test_env_se_token(self):
        token = companion.load_token(environ={companion.TOKEN_ENV: FAKE_TOKEN})
        self.assertEqual(token, FAKE_TOKEN)

    def test_token_na_mile_to_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nahi-hai"
            with mock.patch.object(companion, "_DEFAULT_TOKEN_FILE", missing):
                with self.assertRaises(companion.CompanionError):
                    companion.load_token(environ={})

    def test_chhota_token_refuse(self):
        with self.assertRaises(companion.CompanionError):
            companion.load_token(environ={companion.TOKEN_ENV: "chhota"})

    def test_token_file_600_chale_644_refuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "companion-token"
            path.write_text(FAKE_TOKEN + "\n", encoding="utf-8")
            os.chmod(path, 0o600)
            self.assertEqual(companion.load_token(token_file=path, environ={}),
                             FAKE_TOKEN)
            os.chmod(path, 0o644)
            with self.assertRaises(companion.CompanionError):
                companion.load_token(token_file=path, environ={})

    def test_generate_token_file_600_overwrite_nahi_token_print_nahi(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "companion-token"
            out = io.StringIO()
            with redirect_stdout(out):
                rc = companion.main(["--init-token-file", str(path)])
            self.assertEqual(rc, 0)
            self.assertTrue(path.exists())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            generated = path.read_text(encoding="utf-8").strip()
            self.assertGreaterEqual(len(generated), 32)
            self.assertNotIn(generated, out.getvalue())  # token print nahi hua
            # load_token usi file se kaam kare.
            self.assertEqual(companion.load_token(token_file=path, environ={}),
                             generated)
            # Doosri baar overwrite refuse.
            err = io.StringIO()
            with redirect_stderr(err):
                rc = companion.main(["--init-token-file", str(path)])
            self.assertEqual(rc, 2)
            self.assertEqual(path.read_text(encoding="utf-8").strip(), generated)


class TestLanGuard(unittest.TestCase):
    def test_loopback_pehchan(self):
        self.assertTrue(companion.is_loopback_host("127.0.0.1"))
        self.assertTrue(companion.is_loopback_host("localhost"))
        self.assertTrue(companion.is_loopback_host("::1"))
        self.assertFalse(companion.is_loopback_host("0.0.0.0"))
        self.assertFalse(companion.is_loopback_host("192.168.1.10"))

    def test_lan_bina_allow_lan_start_nahi(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(companion.CompanionError):
                companion.make_server(
                    host="0.0.0.0", port=0, token=FAKE_TOKEN, environ={},
                    sandbox_dir=Path(tmp) / "sandbox",
                    killswitch_path=Path(tmp) / "kill",
                    audit_path=Path(tmp) / "audit.jsonl")


if __name__ == "__main__":
    unittest.main()
