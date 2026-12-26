"""Tests for sarix.cdp against a fake CDP server (stdlib socket/thread).

The fake server speaks real RFC 6455 server-side framing (unmasked
frames, Sec-WebSocket-Accept) and answers CDP commands with canned
results while recording every command it receives, so tests assert the
exact wire shapes. Asli Chrome is NOT tested here: this VM has no
Chrome/Chromium binary (verified 2026-12-26), so real-browser behaviour
remains unverified -- these tests prove the protocol layer only.
"""

import base64
import hashlib
import json
import socket
import struct
import threading
import unittest

from sarix.cdp import CDPClient, CDPError, PolicyBlocked, WS_GUID, discover_targets


# ---------------------------------------------------------------------------
# Fake CDP server
# ---------------------------------------------------------------------------

class FakeCDPServer:
    """One-connection RFC 6455 + CDP fake.

    ``results`` maps CDP method -> result dict (or callable(params)->dict).
    ``behaviour`` flags: bad_accept, event_before_response (method name),
    fragment_response (method name), ping_before_response (method name).
    """

    def __init__(self, results=None, **behaviour):
        self.results = results or {}
        self.behaviour = behaviour
        self.received = []          # decoded CDP command dicts, in order
        self.client_frames_masked = []  # mask bit of each client frame
        self.pongs_received = 0
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(1)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)

    @property
    def ws_url(self):
        return f"ws://127.0.0.1:{self.port}/devtools/page/FAKE1"

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._sock.close()
        self._thread.join(timeout=2)

    # -- server internals -------------------------------------------------

    def _serve(self):
        try:
            conn, _ = self._sock.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(5)
            f = conn.makefile("rb")
            headers = {}
            request_line = f.readline(8192).decode("latin-1")
            self.request_line = request_line.strip()
            while True:
                line = f.readline(8192).decode("latin-1")
                if line in ("\r\n", "\n", ""):
                    break
                name, _, value = line.partition(":")
                headers[name.strip().lower()] = value.strip()
            self.handshake_headers = headers
            if self.behaviour.get("bad_accept"):
                accept = base64.b64encode(b"wrong-wrong-wrong!").decode()
            else:
                accept = base64.b64encode(hashlib.sha1(
                    (headers["sec-websocket-key"] + WS_GUID).encode()
                ).digest()).decode()
            conn.sendall((
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            ).encode("ascii"))
            if self.behaviour.get("bad_accept"):
                return
            while True:
                frame = self._read_frame(f)
                if frame is None:
                    return
                opcode, payload = frame
                if opcode == 0x8:      # close
                    return
                if opcode == 0xA:      # pong
                    self.pongs_received += 1
                    continue
                if opcode != 0x1:
                    continue
                command = json.loads(payload.decode("utf-8"))
                self.received.append(command)
                self._respond(conn, command)

    def _read_frame(self, f):
        head = f.read(2)
        if len(head) < 2:
            return None
        opcode = head[0] & 0x0F
        masked = bool(head[1] & 0x80)
        self.client_frames_masked.append(masked)
        length = head[1] & 0x7F
        if length == 126:
            length = struct.unpack(">H", f.read(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", f.read(8))[0]
        mask = f.read(4) if masked else None
        payload = f.read(length) if length else b""
        if mask:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return opcode, payload

    def _send_frame(self, conn, opcode, payload, fin=True):
        header = bytearray([(0x80 if fin else 0x00) | opcode])
        length = len(payload)
        if length < 126:
            header.append(length)
        elif length <= 0xFFFF:
            header.append(126)
            header += struct.pack(">H", length)
        else:
            header.append(127)
            header += struct.pack(">Q", length)
        conn.sendall(bytes(header) + payload)  # server frames unmasked

    def _respond(self, conn, command):
        method = command["method"]
        if self.behaviour.get("ping_before_response") == method:
            self._send_frame(conn, 0x9, b"hb")
        if self.behaviour.get("event_before_response") == method:
            self._send_frame(conn, 0x1, json.dumps(
                {"method": "Page.loadEventFired",
                 "params": {"timestamp": 1.0}}).encode())
        result = self.results.get(method, {})
        if callable(result):
            result = result(command.get("params", {}))
        if isinstance(result, Exception):
            message = {"id": command["id"],
                       "error": {"code": -32000, "message": str(result)}}
        else:
            message = {"id": command["id"], "result": result}
        payload = json.dumps(message).encode()
        if self.behaviour.get("fragment_response") == method:
            half = len(payload) // 2
            self._send_frame(conn, 0x1, payload[:half], fin=False)
            self._send_frame(conn, 0x0, payload[half:], fin=True)
        else:
            self._send_frame(conn, 0x1, payload)


DEFAULT_RESULTS = {
    "Page.navigate": {"frameId": "F1", "loaderId": "L1"},
    "Runtime.evaluate": {"result": {"type": "string", "value": "Example"}},
    "DOM.getDocument": {"root": {"nodeId": 1}},
    "DOM.querySelector": {"nodeId": 42},
    "Input.dispatchMouseEvent": {},
    "Input.insertText": {},
    "Input.dispatchKeyEvent": {},
}


def make_client(server):
    return CDPClient(server.ws_url, timeout=5).connect()


# ---------------------------------------------------------------------------
# Handshake / framing
# ---------------------------------------------------------------------------

class TestHandshakeAndFraming(unittest.TestCase):
    def test_handshake_sends_rfc6455_headers(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            client.navigate("https://example.com/")
            client.close()
            self.assertEqual(server.request_line,
                             "GET /devtools/page/FAKE1 HTTP/1.1")
            h = server.handshake_headers
            self.assertEqual(h["upgrade"], "websocket")
            self.assertEqual(h["sec-websocket-version"], "13")
            self.assertEqual(len(base64.b64decode(h["sec-websocket-key"])), 16)

    def test_bad_accept_rejected(self):
        with FakeCDPServer(DEFAULT_RESULTS, bad_accept=True) as server:
            with self.assertRaises(CDPError):
                make_client(server)

    def test_client_frames_are_masked(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            client.navigate("https://example.com/")
            client.type_text("hello")
            client.close()
            self.assertTrue(server.client_frames_masked)
            self.assertTrue(all(server.client_frames_masked),
                            "every client frame must carry the mask bit")

    def test_wss_rejected(self):
        with self.assertRaises(CDPError):
            CDPClient("wss://127.0.0.1:9222/devtools/page/X")

    def test_fragmented_response_reassembled(self):
        with FakeCDPServer(DEFAULT_RESULTS,
                           fragment_response="Runtime.evaluate") as server:
            client = make_client(server)
            self.assertEqual(client.evaluate("document.title"), "Example")
            client.close()

    def test_ping_answered_with_pong(self):
        with FakeCDPServer(DEFAULT_RESULTS,
                           ping_before_response="Page.navigate") as server:
            client = make_client(server)
            client.navigate("https://example.com/")
            # Next command flushes the pong through the server loop.
            client.type_text("x")
            client.close()
            server._thread.join(timeout=2)
            self.assertGreaterEqual(server.pongs_received, 1)

    def test_large_payload_roundtrip(self):
        big = "x" * 70_000  # forces 64-bit length on both directions
        results = dict(DEFAULT_RESULTS)
        results["Runtime.evaluate"] = {
            "result": {"type": "string", "value": big}}
        with FakeCDPServer(results) as server:
            client = make_client(server)
            self.assertEqual(client.evaluate("big()"), big)
            client.close()

    def test_event_before_response_collected(self):
        with FakeCDPServer(DEFAULT_RESULTS,
                           event_before_response="Page.navigate") as server:
            client = make_client(server)
            client.navigate("https://example.com/")
            client.close()
            self.assertEqual(len(client.events), 1)
            self.assertEqual(client.events[0]["method"], "Page.loadEventFired")


# ---------------------------------------------------------------------------
# CDP commands
# ---------------------------------------------------------------------------

class TestCommands(unittest.TestCase):
    def test_navigate_command_shape(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            result = client.navigate("https://example.com/path")
            client.close()
            self.assertEqual(result["frameId"], "F1")
            self.assertEqual(server.received, [{
                "id": 1, "method": "Page.navigate",
                "params": {"url": "https://example.com/path"}}])

    def test_navigate_error_text_raises(self):
        results = dict(DEFAULT_RESULTS)
        results["Page.navigate"] = {"frameId": "F1",
                                    "errorText": "net::ERR_NAME_NOT_RESOLVED"}
        with FakeCDPServer(results) as server:
            client = make_client(server)
            with self.assertRaises(CDPError):
                client.navigate("https://nope.invalid/")
            client.close()

    def test_evaluate_roundtrip_and_params(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            self.assertEqual(client.evaluate("document.title"), "Example")
            client.close()
            cmd = server.received[0]
            self.assertEqual(cmd["method"], "Runtime.evaluate")
            self.assertEqual(cmd["params"]["expression"], "document.title")
            self.assertTrue(cmd["params"]["returnByValue"])

    def test_evaluate_js_exception_raises(self):
        results = dict(DEFAULT_RESULTS)
        results["Runtime.evaluate"] = {
            "result": {"type": "object"},
            "exceptionDetails": {"text": "Uncaught",
                                 "exception": {"description": "ReferenceError: x"}}}
        with FakeCDPServer(results) as server:
            client = make_client(server)
            with self.assertRaises(CDPError):
                client.evaluate("x")
            client.close()

    def test_cdp_error_response_raises(self):
        results = dict(DEFAULT_RESULTS)
        results["Page.navigate"] = Exception("Cannot navigate")
        with FakeCDPServer(results) as server:
            client = make_client(server)
            with self.assertRaises(CDPError):
                client.navigate("https://example.com/")
            client.close()

    def test_query_selector(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            self.assertEqual(client.query_selector("#login"), 42)
            client.close()
            methods = [c["method"] for c in server.received]
            self.assertEqual(methods, ["DOM.getDocument", "DOM.querySelector"])
            self.assertEqual(server.received[1]["params"],
                             {"nodeId": 1, "selector": "#login"})

    def test_click_press_release_sequence(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            client.click(120.5, 80)
            client.close()
            self.assertEqual(
                [(c["method"], c["params"]["type"], c["params"]["x"],
                  c["params"]["y"], c["params"]["button"])
                 for c in server.received],
                [("Input.dispatchMouseEvent", "mousePressed", 120.5, 80, "left"),
                 ("Input.dispatchMouseEvent", "mouseReleased", 120.5, 80, "left")])

    def test_click_selector_uses_element_centre(self):
        results = dict(DEFAULT_RESULTS)
        results["Runtime.evaluate"] = {
            "result": {"type": "object", "value": {"x": 50, "y": 60}}}
        with FakeCDPServer(results) as server:
            client = make_client(server)
            client.click_selector("#btn")
            client.close()
            mouse = [c for c in server.received
                     if c["method"] == "Input.dispatchMouseEvent"]
            self.assertEqual(len(mouse), 2)
            self.assertEqual((mouse[0]["params"]["x"], mouse[0]["params"]["y"]),
                             (50, 60))

    def test_click_selector_missing_element_raises(self):
        results = dict(DEFAULT_RESULTS)
        results["Runtime.evaluate"] = {"result": {"type": "object",
                                                  "value": None}}
        with FakeCDPServer(results) as server:
            client = make_client(server)
            with self.assertRaises(CDPError):
                client.click_selector("#missing")
            client.close()

    def test_type_text_and_press_key(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            client.type_text("namaste")
            client.press_key("Tab")
            client.close()
            self.assertEqual(server.received[0]["method"], "Input.insertText")
            self.assertEqual(server.received[0]["params"], {"text": "namaste"})
            keys = server.received[1:]
            self.assertEqual(
                [(c["method"], c["params"]["type"], c["params"]["key"])
                 for c in keys],
                [("Input.dispatchKeyEvent", "keyDown", "Tab"),
                 ("Input.dispatchKeyEvent", "keyUp", "Tab")])


# ---------------------------------------------------------------------------
# Policy gate (logged-in session safety)
# ---------------------------------------------------------------------------

class TestPolicyGate(unittest.TestCase):
    def test_submit_form_blocked_without_approval_sends_nothing(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            with self.assertRaises(PolicyBlocked) as ctx:
                client.submit_form("#login-form")
            client.close()
            self.assertEqual(ctx.exception.decision["tier"], "T2")
            self.assertEqual(server.received, [],
                             "blocked action must not reach the wire")

    def test_submit_form_with_approval_goes_through(self):
        results = dict(DEFAULT_RESULTS)
        results["Runtime.evaluate"] = {
            "result": {"type": "string", "value": "submitted"}}
        with FakeCDPServer(results) as server:
            client = make_client(server)
            self.assertEqual(
                client.submit_form("#login-form", approved=True), "submitted")
            client.close()
            self.assertEqual(len(server.received), 1)
            self.assertIn("requestSubmit",
                          server.received[0]["params"]["expression"])

    def test_send_intent_click_blocked(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            with self.assertRaises(PolicyBlocked):
                client.click(10, 10, intent="send")
            client.close()
            self.assertEqual(server.received, [])

    def test_pay_intent_click_blocked_t4(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            with self.assertRaises(PolicyBlocked) as ctx:
                client.click_selector("#pay-now", intent="pay")
            client.close()
            self.assertEqual(ctx.exception.decision["tier"], "T4")
            self.assertEqual(server.received, [])

    def test_enter_submit_intent_blocked_plain_enter_allowed(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            with self.assertRaises(PolicyBlocked):
                client.press_key("Enter", intent="submit")
            client.press_key("Enter")  # no intent: plain key, allowed
            client.close()
            self.assertEqual(len(server.received), 2)  # keyDown+keyUp only

    def test_evaluate_submit_pattern_gated(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            with self.assertRaises(PolicyBlocked):
                client.evaluate("document.forms[0].submit()")
            with self.assertRaises(PolicyBlocked):
                client.evaluate(
                    "fetch('/send', {method: 'POST', body: 'x'})")
            client.close()
            self.assertEqual(server.received, [])

    def test_plain_click_and_type_not_gated(self):
        with FakeCDPServer(DEFAULT_RESULTS) as server:
            client = make_client(server)
            client.click(1, 2)
            client.type_text("draft text, not sent")
            client.close()
            self.assertEqual(len(server.received), 3)


# ---------------------------------------------------------------------------
# Target discovery
# ---------------------------------------------------------------------------

class TestDiscoverTargets(unittest.TestCase):
    def test_no_chrome_listening_raises_clear_error(self):
        # Bind then release a port so nothing listens there.
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        with self.assertRaises(CDPError):
            discover_targets(f"http://127.0.0.1:{port}", timeout=2)


if __name__ == "__main__":
    unittest.main()
