"""Tests for sarix.cdp_deep against a fake CDP server (stdlib only).

Reuses the Wave 2 fake RFC 6455/CDP server from tests/test_cdp.py and
extends it to emit Network/Page events before/after command responses.
Asli Chrome is NOT tested: this VM has no Chrome/Chromium binary
(re-checked 2026-12-26), so these tests prove protocol shapes, event
ingestion, redaction, and login-gate logic only -- not real-browser
rendering, event timing, or DOMSnapshot payloads on real pages.
"""

import base64
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

try:  # unittest discover -s tests
    from test_cdp import DEFAULT_RESULTS, FakeCDPServer
except ImportError:  # python -m unittest tests.test_cdp_deep
    from tests.test_cdp import DEFAULT_RESULTS, FakeCDPServer

from sarix.cdp import CDPError, PolicyBlocked
from sarix.cdp_deep import (
    DeepCDPClient, LoginGateBlocked, NetworkLog, assess_login_state,
    redact_headers, redact_url,
)

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"fake-png-payload"
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"fake-jpeg"
PDF_BYTES = b"%PDF-1.4\n%fake-pdf\n%%EOF"

NORMAL_PROBE = {
    "url": "http://127.0.0.1:8000/index.html", "title": "Local page",
    "passwordFieldCount": 0, "otpFieldCount": 0, "usernameFieldCount": 0,
    "forms": [], "bodyTextSample": "Welcome to the local test page",
}
LOGIN_PROBE = {
    "url": "http://127.0.0.1:8000/login?next=/home&token=sekret123",
    "title": "Sign in",
    "passwordFieldCount": 1, "otpFieldCount": 0, "usernameFieldCount": 1,
    "forms": [{"action": "http://127.0.0.1:8000/login", "id": "login-form",
               "name": "", "className": "", "hasPassword": True,
               "hasUsername": True}],
    "bodyTextSample": "Sign in to continue",
}

NETWORK_EVENTS = [
    {"method": "Network.requestWillBeSent", "params": {
        "requestId": "R1", "loaderId": "L1", "type": "Document",
        "timestamp": 100.0, "wallTime": 1766700000.0,
        "request": {
            "url": "http://127.0.0.1:8000/index.html?token=sekret123&x=1",
            "method": "GET",
            "headers": {"Authorization": "Bearer abcdefghij",
                        "Cookie": "session=xyz", "Accept": "text/html"}}}},
    {"method": "Network.responseReceived", "params": {
        "requestId": "R1", "type": "Document", "timestamp": 100.1,
        "response": {"url": "http://127.0.0.1:8000/index.html",
                     "status": 200, "mimeType": "text/html",
                     "headers": {"Content-Type": "text/html",
                                 "Set-Cookie": "session=xyz; HttpOnly"}}}},
    {"method": "Network.loadingFinished", "params": {
        "requestId": "R1", "timestamp": 100.2, "encodedDataLength": 4321}},
    {"method": "Page.loadEventFired", "params": {"timestamp": 100.3}},
]


class DeepFakeCDPServer(FakeCDPServer):
    """Wave 2 fake + queued events around responses + mutable probe.

    ``events_before``/``events_after``: method -> [event dicts] sent
    just before/after that command's response. ``probe`` is what the
    login-probe Runtime.evaluate returns; tests flip it to simulate
    landing on a login page. Other evaluates return ``eval_value``.
    """

    def __init__(self, results=None, events_before=None, events_after=None,
                 probe=None, eval_value=None):
        super().__init__(results)
        self.events_before = events_before or {}
        self.events_after = events_after or {}
        self.probe = NORMAL_PROBE if probe is None else probe
        self.eval_value = eval_value

    def _respond(self, conn, command):
        method = command["method"]
        for event in self.events_before.get(method, []):
            self._send_frame(conn, 0x1, json.dumps(event).encode())
        if method == "Runtime.evaluate" and \
                "passwordFieldCount" in command["params"]["expression"]:
            result = {"result": {"type": "object", "value": self.probe}}
            if isinstance(self.probe, Exception):
                result = {"result": {"type": "object"},
                          "exceptionDetails": {
                              "text": "Uncaught",
                              "exception": {"description": str(self.probe)}}}
            self._send_frame(conn, 0x1, json.dumps(
                {"id": command["id"], "result": result}).encode())
        elif method == "Runtime.evaluate" and self.eval_value is not None:
            result = {"result": {"type": "object", "value": self.eval_value}}
            self._send_frame(conn, 0x1, json.dumps(
                {"id": command["id"], "result": result}).encode())
        else:
            super()._respond(conn, command)
        for event in self.events_after.get(method, []):
            self._send_frame(conn, 0x1, json.dumps(event).encode())


def deep_results(**overrides):
    results = dict(DEFAULT_RESULTS)
    results.update({
        "Page.enable": {}, "Network.enable": {}, "Network.disable": {},
        "DOM.enable": {},
        "Page.captureScreenshot": {
            "data": base64.b64encode(PNG_BYTES).decode()},
        "Page.printToPDF": {"data": base64.b64encode(PDF_BYTES).decode()},
        "DOMSnapshot.captureSnapshot": {
            "documents": [{"nodes": {"nodeName": [0, 1, 2]},
                           "layout": {"nodeIndex": [0, 1]}}],
            "strings": ["HTML", "BODY", "api_key=sk-live-1234567890"]},
    })
    results.update(overrides)
    return results


def make_client(server):
    return DeepCDPClient(server.ws_url, timeout=5).connect()


def methods(server):
    return [c["method"] for c in server.received]


# ---------------------------------------------------------------------------
# Pure login assessment + redaction
# ---------------------------------------------------------------------------

class TestAssessLoginState(unittest.TestCase):
    def test_password_field_is_login_high_confidence(self):
        a = assess_login_state(LOGIN_PROBE)
        self.assertTrue(a.is_login_page)
        self.assertEqual(a.confidence, "high")
        self.assertIn("token=***REDACTED***", a.url)  # query secret hidden

    def test_normal_page_not_login(self):
        a = assess_login_state(NORMAL_PROBE)
        self.assertFalse(a.is_login_page)
        self.assertEqual(a.confidence, "none")

    def test_email_first_login_form_without_password(self):
        probe = dict(NORMAL_PROBE, url="https://example.com/signin",
                     usernameFieldCount=1,
                     forms=[{"action": "/signin", "id": "", "name": "",
                             "className": "", "hasPassword": False,
                             "hasUsername": True}])
        a = assess_login_state(probe)
        self.assertTrue(a.is_login_page)
        self.assertEqual(a.confidence, "medium")

    def test_login_url_alone_without_fields_not_gated(self):
        probe = dict(NORMAL_PROBE, url="https://example.com/login",
                     title="How to log in: a guide",
                     bodyTextSample="This article explains login flows")
        self.assertFalse(assess_login_state(probe).is_login_page)

    def test_otp_field_is_credential_page(self):
        probe = dict(NORMAL_PROBE, otpFieldCount=1)
        a = assess_login_state(probe)
        self.assertTrue(a.is_login_page)
        self.assertEqual(a.confidence, "high")

    def test_change_password_screen_gated(self):
        probe = dict(NORMAL_PROBE, url="https://example.com/settings",
                     passwordFieldCount=2)
        self.assertTrue(assess_login_state(probe).is_login_page)

    def test_non_dict_probe_fails_closed(self):
        a = assess_login_state("Example")
        self.assertTrue(a.is_login_page)
        self.assertEqual(a.confidence, "unknown")


class TestRedaction(unittest.TestCase):
    def test_redact_url_drops_userinfo_fragment_and_secrets(self):
        out = redact_url("https://user:pw@example.com/a?token=abc&x=1#frag")
        self.assertNotIn("pw", out)
        self.assertNotIn("abc", out)
        self.assertNotIn("frag", out)
        self.assertIn("x=1", out)

    def test_redact_headers(self):
        out = redact_headers({"Authorization": "Bearer abcdefghij",
                              "Cookie": "s=1", "Accept": "text/html"})
        self.assertEqual(out["Authorization"], "***REDACTED***")
        self.assertEqual(out["Cookie"], "***REDACTED***")
        self.assertEqual(out["Accept"], "text/html")


class TestNetworkLogUnit(unittest.TestCase):
    def test_out_of_order_and_failed_events(self):
        log = NetworkLog()
        log.ingest({"method": "Network.responseReceived", "params": {
            "requestId": "R9", "type": "XHR",
            "response": {"url": "http://127.0.0.1/api", "status": 500,
                         "mimeType": "application/json", "headers": {}}}})
        log.ingest({"method": "Network.loadingFailed", "params": {
            "requestId": "R9", "errorText": "net::ERR_FAILED"}})
        log.ingest({"method": "Page.loadEventFired", "params": {}})
        entries = log.entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["status"], 500)
        self.assertTrue(entries[0]["failed"])
        summary = log.summary()
        self.assertEqual(summary["by_status_class"], {"5xx": 1})
        self.assertEqual(summary["failed"], 1)

    def test_post_data_never_stored(self):
        log = NetworkLog()
        log.ingest({"method": "Network.requestWillBeSent", "params": {
            "requestId": "R2", "type": "Document",
            "request": {"url": "http://127.0.0.1/login", "method": "POST",
                        "headers": {}, "hasPostData": True,
                        "postData": "password=hunter2"}}})
        entry = log.entries()[0]
        self.assertTrue(entry["has_post_data"])
        self.assertNotIn("hunter2", json.dumps(entry))


# ---------------------------------------------------------------------------
# Screenshot / PDF / DOM snapshot / domains over the wire
# ---------------------------------------------------------------------------

class TestCaptureDomains(unittest.TestCase):
    def test_enable_domains_order_and_post_data_cap(self):
        with DeepFakeCDPServer(deep_results()) as server:
            client = make_client(server)
            client.enable_domains()
            client.close()
            self.assertEqual(methods(server),
                             ["Page.enable", "Network.enable", "DOM.enable"])
            net = server.received[1]
            self.assertEqual(net["params"]["maxPostDataSize"], 0)

    def test_screenshot_png_roundtrip_and_params(self):
        with DeepFakeCDPServer(deep_results()) as server:
            client = make_client(server)
            data = client.capture_screenshot(
                clip={"x": 0, "y": 0, "width": 800, "height": 600})
            client.close()
            self.assertEqual(data, PNG_BYTES)
            cmd = server.received[0]
            self.assertEqual(cmd["method"], "Page.captureScreenshot")
            self.assertEqual(cmd["params"]["format"], "png")
            self.assertEqual(cmd["params"]["clip"]["scale"], 1)

    def test_screenshot_jpeg_quality_and_save(self):
        results = deep_results(**{"Page.captureScreenshot": {
            "data": base64.b64encode(JPEG_BYTES).decode()}})
        with DeepFakeCDPServer(results) as server:
            client = make_client(server)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "shot.jpg"
                data = client.capture_screenshot(
                    format="jpeg", quality=80, save_to=path)
                self.assertEqual(path.read_bytes(), JPEG_BYTES)
            client.close()
            self.assertEqual(data, JPEG_BYTES)
            self.assertEqual(server.received[0]["params"]["quality"], 80)

    def test_screenshot_validation_sends_nothing(self):
        with DeepFakeCDPServer(deep_results()) as server:
            client = make_client(server)
            for kwargs in ({"format": "gif"},
                           {"format": "png", "quality": 50},
                           {"format": "jpeg", "quality": 101},
                           {"clip": {"x": 0, "y": 0, "width": 0,
                                     "height": 10}}):
                with self.assertRaises(CDPError):
                    client.capture_screenshot(**kwargs)
            client.close()
            self.assertEqual(server.received, [])

    def test_screenshot_wrong_magic_and_bad_base64_raise(self):
        for payload in (base64.b64encode(b"not-a-png").decode(),
                        "!!!not-base64!!!", ""):
            results = deep_results(
                **{"Page.captureScreenshot": {"data": payload}})
            with DeepFakeCDPServer(results) as server:
                client = make_client(server)
                with self.assertRaises(CDPError):
                    client.capture_screenshot()
                client.close()

    def test_print_to_pdf_roundtrip_and_params(self):
        with DeepFakeCDPServer(deep_results()) as server:
            client = make_client(server)
            data = client.print_to_pdf(landscape=True, scale=0.9)
            client.close()
            self.assertEqual(data, PDF_BYTES)
            cmd = server.received[0]
            self.assertEqual(cmd["method"], "Page.printToPDF")
            self.assertEqual(cmd["params"]["transferMode"],
                             "ReturnAsBase64")
            self.assertTrue(cmd["params"]["landscape"])
            self.assertEqual(cmd["params"]["scale"], 0.9)

    def test_print_to_pdf_validation_and_wrong_magic(self):
        with DeepFakeCDPServer(deep_results()) as server:
            client = make_client(server)
            with self.assertRaises(CDPError):
                client.print_to_pdf(scale=3.0)
            with self.assertRaises(CDPError):
                client.print_to_pdf(margin_top=-1)
            client.close()
            self.assertEqual(server.received, [])
        results = deep_results(**{"Page.printToPDF": {
            "data": base64.b64encode(b"not a pdf").decode()}})
        with DeepFakeCDPServer(results) as server:
            client = make_client(server)
            with self.assertRaises(CDPError):
                client.print_to_pdf()
            client.close()

    def test_dom_snapshot_summary_and_secret_scrub(self):
        with DeepFakeCDPServer(deep_results()) as server:
            client = make_client(server)
            snap = client.dom_snapshot()
            client.close()
            self.assertEqual(snap.summary, {"documents": 1, "nodes": 3,
                                            "strings": 3,
                                            "layout_nodes": 2})
            self.assertNotIn("sk-live-1234567890", json.dumps(snap.raw))
            cmd = server.received[0]
            self.assertEqual(cmd["method"], "DOMSnapshot.captureSnapshot")
            self.assertEqual(cmd["params"]["computedStyles"], [])
            self.assertTrue(cmd["params"]["includeDOMRects"])


# ---------------------------------------------------------------------------
# Network events: interleaved, pumped, waited for
# ---------------------------------------------------------------------------

class TestNetworkEvents(unittest.TestCase):
    def test_events_interleaved_with_navigate_ingested_and_redacted(self):
        with DeepFakeCDPServer(
                deep_results(),
                events_before={"Page.navigate": NETWORK_EVENTS}) as server:
            client = make_client(server)
            client.enable_domains()
            client.navigate("http://127.0.0.1:8000/index.html")
            client.close()
            entries = client.network_log.entries()
            self.assertEqual(len(entries), 1)
            entry = entries[0]
            self.assertEqual((entry["method"], entry["status"],
                              entry["finished"], entry["encoded_data_length"]),
                             ("GET", 200, True, 4321))
            blob = json.dumps(entry)
            self.assertNotIn("sekret123", blob)
            self.assertNotIn("Bearer abcdefghij", blob)
            self.assertNotIn("session=xyz", blob)
            self.assertEqual(client.network_log.summary()["total"], 1)
            self.assertEqual([e["method"] for e in client.other_events],
                             ["Page.loadEventFired"])

    def test_pump_events_collects_async_network_event(self):
        event = {"method": "Network.requestWillBeSent", "params": {
            "requestId": "R7", "type": "Script",
            "request": {"url": "http://127.0.0.1:8000/app.js",
                        "method": "GET", "headers": {}}}}
        with DeepFakeCDPServer(
                deep_results(),
                events_after={"Network.enable": [event]}) as server:
            client = make_client(server)
            client.network_enable()
            pumped = client.pump_events(timeout=2)
            client.close()
            self.assertEqual([e["method"] for e in pumped],
                             ["Network.requestWillBeSent"])
            self.assertEqual(client.network_log.entries()[0]["type"],
                             "Script")

    def test_pump_events_timeout_returns_empty(self):
        with DeepFakeCDPServer(deep_results()) as server:
            client = make_client(server)
            self.assertEqual(client.pump_events(timeout=0.2), [])
            client.close()

    def test_pump_timeout_mid_frame_is_resumable(self):
        # Regression: socket.makefile() readers die on timeout, so a
        # pump timeout used to poison every later read. The Wave 3
        # buffer parser must resume even when the timeout lands in
        # the middle of a frame.
        event = {"method": "Network.loadingFinished", "params": {
            "requestId": "R5", "encodedDataLength": 10}}
        payload = json.dumps(event).encode()

        class SplitFrameServer(DeepFakeCDPServer):
            def _respond(self, conn, command):
                super()._respond(conn, command)
                if command["method"] == "Network.enable":
                    frame = bytes([0x81, len(payload)]) + payload
                    half = len(frame) // 2
                    conn.sendall(frame[:half])

                    def rest():
                        time.sleep(0.4)
                        try:
                            conn.sendall(frame[half:])
                        except OSError:
                            pass
                    threading.Thread(target=rest, daemon=True).start()

        with SplitFrameServer(deep_results()) as server:
            client = make_client(server)
            client.network_enable()
            self.assertEqual(client.pump_events(timeout=0.15), [])
            pumped = client.pump_events(timeout=2)   # resumes mid-frame
            self.assertEqual([e["method"] for e in pumped],
                             ["Network.loadingFinished"])
            # And ordinary commands still work after pump timeouts.
            self.assertEqual(client.capture_screenshot(), PNG_BYTES)
            client.close()

    def test_wait_for_event_buffered_and_timeout(self):
        with DeepFakeCDPServer(
                deep_results(),
                events_before={"Page.navigate": NETWORK_EVENTS}) as server:
            client = make_client(server)
            client.navigate("http://127.0.0.1:8000/")
            event = client.wait_for_event("Page.loadEventFired", timeout=1)
            self.assertEqual(event["method"], "Page.loadEventFired")
            with self.assertRaises(CDPError):
                client.wait_for_event("Page.frameNavigated", timeout=0.2)
            client.close()


# ---------------------------------------------------------------------------
# Login gate over the wire
# ---------------------------------------------------------------------------

class TestLoginGate(unittest.TestCase):
    def test_interactions_blocked_on_login_page_nothing_sent(self):
        with DeepFakeCDPServer(deep_results(), probe=LOGIN_PROBE) as server:
            client = make_client(server)
            for action in (lambda: client.click(10, 10),
                           lambda: client.type_text("hunter2"),
                           lambda: client.press_key("Enter"),
                           lambda: client.submit_form("#login-form"),
                           lambda: client.click_selector("#login-btn"),
                           lambda: client.guarded_evaluate("document.title")):
                with self.assertRaises(LoginGateBlocked) as ctx:
                    action()
                self.assertEqual(ctx.exception.decision["tier"], "T2")
                self.assertTrue(ctx.exception.assessment.is_login_page)
                self.assertNotIn("hunter2", str(ctx.exception))
            client.close()
            # Only read-only probes reached the wire; no Input.* at all.
            self.assertTrue(server.received)
            self.assertEqual(set(methods(server)), {"Runtime.evaluate"})

    def test_approved_interaction_on_login_page_goes_through(self):
        with DeepFakeCDPServer(deep_results(), probe=LOGIN_PROBE) as server:
            client = make_client(server)
            client.click(10, 10, approved=True)
            client.type_text("typed-after-approval", approved=True)
            client.close()
            self.assertIn("Input.dispatchMouseEvent", methods(server))
            self.assertIn("Input.insertText", methods(server))
            self.assertEqual(len(client.login_approvals), 2)
            self.assertNotIn("typed-after-approval",
                             json.dumps(client.login_approvals))

    def test_normal_page_interactions_not_gated(self):
        with DeepFakeCDPServer(deep_results(), probe=NORMAL_PROBE,
                               eval_value={"x": 50, "y": 60}) as server:
            client = make_client(server)
            client.click(1, 2)
            client.type_text("hello")
            client.press_key("Tab")
            client.click_selector("#btn")   # probes once, rect, click
            client.close()
            self.assertEqual(client.login_approvals, [])
            self.assertEqual(methods(server).count(
                "Input.dispatchMouseEvent"), 4)  # 2 clicks x press/release

    def test_probe_failure_fails_closed_unless_approved(self):
        with DeepFakeCDPServer(deep_results(),
                               probe=Exception("probe exploded")) as server:
            client = make_client(server)
            with self.assertRaises(LoginGateBlocked) as ctx:
                client.click(1, 1)
            self.assertEqual(ctx.exception.assessment.confidence, "unknown")
            client.click(1, 1, approved=True)
            client.close()
            self.assertIn("Input.dispatchMouseEvent", methods(server))

    def test_read_only_capture_allowed_on_login_page(self):
        with DeepFakeCDPServer(deep_results(), probe=LOGIN_PROBE) as server:
            client = make_client(server)
            self.assertEqual(client.capture_screenshot(), PNG_BYTES)
            self.assertEqual(client.print_to_pdf(), PDF_BYTES)
            assessment = client.probe_login_state()
            client.close()
            self.assertTrue(assessment.is_login_page)

    def test_intent_gate_still_applies_under_login_gate(self):
        # Normal page, but a pay-intent click: Wave 2 T4 gate fires.
        with DeepFakeCDPServer(deep_results(), probe=NORMAL_PROBE) as server:
            client = make_client(server)
            with self.assertRaises(PolicyBlocked) as ctx:
                client.click(1, 1, intent="pay")
            self.assertEqual(ctx.exception.decision["tier"], "T4")
            self.assertNotIsInstance(ctx.exception, LoginGateBlocked)
            client.close()


# ---------------------------------------------------------------------------
# Pura flow: navigate -> screenshot -> PDF -> network log -> login block
# ---------------------------------------------------------------------------

class TestFullFlow(unittest.TestCase):
    def test_local_page_flow_then_login_gate_block(self):
        with DeepFakeCDPServer(
                deep_results(),
                events_before={"Page.navigate": NETWORK_EVENTS}) as server:
            client = make_client(server)

            # 1. Domains on, phir local page par navigate (network
            #    events navigate response ke saath interleaved aate hain).
            client.enable_domains()
            nav = client.navigate("http://127.0.0.1:8000/index.html")
            self.assertEqual(nav["frameId"], "F1")
            load = client.wait_for_event("Page.loadEventFired", timeout=1)
            self.assertEqual(load["method"], "Page.loadEventFired")

            # 2. Screenshot + PDF + DOM snapshot.
            self.assertEqual(client.capture_screenshot(), PNG_BYTES)
            self.assertEqual(client.print_to_pdf(), PDF_BYTES)
            self.assertEqual(client.dom_snapshot().summary["nodes"], 3)

            # 3. Network log: ek request, 200, finished, secrets redacted.
            summary = client.network_log.summary()
            self.assertEqual(summary, {
                "total": 1, "finished": 1, "failed": 0,
                "by_status_class": {"2xx": 1}, "by_method": {"GET": 1},
                "by_type": {"Document": 1}})

            # 4. Page ab login page ban gaya (probe flip = nayi page
            #    state): interaction block, approval maango, kuch bhejo mat.
            server.probe = LOGIN_PROBE
            before = len(server.received)
            with self.assertRaises(LoginGateBlocked) as ctx:
                client.type_text("my-password")
            self.assertEqual(ctx.exception.decision["tier"], "T2")
            sent = methods(server)[before:]
            self.assertEqual(sent, ["Runtime.evaluate"])  # sirf probe

            # 5. Human approval ke baad wahi action jaata hai.
            client.type_text("my-password", approved=True)
            self.assertEqual(methods(server)[-1], "Input.insertText")
            client.close()

            # Wire order ka pura saboot.
            self.assertEqual(methods(server)[:6], [
                "Page.enable", "Network.enable", "DOM.enable",
                "Page.navigate", "Page.captureScreenshot",
                "Page.printToPDF"])

    def test_capture_page_convenience_flow(self):
        with DeepFakeCDPServer(
                deep_results(),
                events_before={"Page.navigate": NETWORK_EVENTS}) as server:
            client = make_client(server)
            out = client.capture_page("http://127.0.0.1:8000/index.html",
                                      pump_timeout=0.2)
            client.close()
            self.assertEqual(out["screenshot_png"], PNG_BYTES)
            self.assertEqual(out["pdf"], PDF_BYTES)
            self.assertEqual(out["network_summary"]["total"], 1)
            self.assertFalse(out["login"]["is_login_page"])
            self.assertEqual(out["dom_summary"]["documents"], 1)


if __name__ == "__main__":
    unittest.main()
