"""Sarix CDP browser control (Wave 2, Lane 2): Chrome DevTools Protocol client.

What this module really does
----------------------------
A from-scratch, standard-library-only RFC 6455 WebSocket *client*
(handshake with ``Sec-WebSocket-Accept`` verification, masked client
frames, 7/16/64-bit payload lengths, fragmented-message reassembly,
ping->pong, close) plus a CDP command layer on top of it:

- ``Page.navigate``            -- :meth:`CDPClient.navigate`
- ``Runtime.evaluate``         -- :meth:`CDPClient.evaluate`
- ``DOM.getDocument`` / ``DOM.querySelector`` -- :meth:`CDPClient.query_selector`
- ``Input.dispatchMouseEvent`` -- :meth:`CDPClient.click` / ``click_selector``
- ``Input.insertText`` / ``Input.dispatchKeyEvent`` --
  :meth:`CDPClient.type_text` / :meth:`CDPClient.press_key`
- form submit                  -- :meth:`CDPClient.submit_form` (policy-gated)

``discover_targets()`` reads ``http://127.0.0.1:9222/json`` (the endpoint
Chrome exposes when started with ``--remote-debugging-port``) and returns
the target list, including each target's ``webSocketDebuggerUrl``.

Safety gate (logged-in sessions)
--------------------------------
A CDP session attached to a logged-in browser can send mail, submit
forms, or pay as the user. Send/submit/pay/delete-shaped actions are
therefore classified through :class:`sarix.policy.PolicyEngine` *before*
anything is sent over the wire: T2 (send), T3 (delete) and T4 (pay)
actions raise :class:`PolicyBlocked` unless the caller passes the
explicit ``approved=True`` argument (the human-approval flag lives
outside the policy engine, exactly as policy.py requires). T5 is never
unlocked. ``evaluate()`` is gated the same way when the expression
contains an obvious submit/send pattern (``.submit(``, ``requestSubmit``,
``fetch(`` with a POST method, ``XMLHttpRequest`` send) -- that heuristic
is a speed bump, not a proof: arbitrary JS can always find another way
to mutate a page, so callers must still treat evaluate as powerful.

What this module does NOT do (no fake capability)
-------------------------------------------------
- **Asli browser untested**: this VM has no Chrome/Chromium binary, so
  the client is verified only against a fake CDP server (stdlib
  socket/thread) in ``tests/test_cdp.py`` -- handshake, frame masking,
  message roundtrip, and command shapes. Real-Chrome behaviour (event
  ordering, target lifecycle, ``--remote-debugging-port`` quirks) is
  NOT verified yet.
- No TLS WebSocket (``wss://``): CDP debugging endpoints are plain
  ``ws://`` on localhost; anything else is rejected.
- Screenshot/PDF/Network/DOM-snapshot domains and the live login-page
  gate live in ``sarix.cdp_deep`` (Wave 3), built on this client.
- It does not launch Chrome; the caller starts Chrome with
  ``--remote-debugging-port=9222`` and passes the target's
  ``webSocketDebuggerUrl`` (see :func:`discover_targets`).

Python 3.12, standard library only.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
import struct
from typing import Any
from urllib.parse import urlparse
from urllib.request import urlopen

from sarix.policy import PolicyEngine

__all__ = [
    "WebSocketClient",
    "CDPClient",
    "CDPError",
    "PolicyBlocked",
    "discover_targets",
    "WS_GUID",
]

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"  # RFC 6455 magic string
DEFAULT_TIMEOUT = 10.0  # seconds

_OP_TEXT = 0x1
_OP_BINARY = 0x2
_OP_CLOSE = 0x8
_OP_PING = 0x9
_OP_PONG = 0xA
_OP_CONTINUATION = 0x0


class CDPError(RuntimeError):
    """Protocol or CDP-level error (bad handshake, error response, close)."""


class PolicyBlocked(CDPError):
    """A send/submit/pay/delete-shaped action was blocked by policy.

    Carries the policy ``decision`` dict so the caller can show the human
    exactly which tier fired and why.
    """

    def __init__(self, decision: dict, what: str) -> None:
        self.decision = decision
        super().__init__(
            f"{what} blocked by policy (tier {decision.get('tier')}): "
            f"{decision.get('reason')}; pass approved=True only after "
            f"explicit human approval"
        )


# ---------------------------------------------------------------------------
# RFC 6455 WebSocket client (stdlib socket only)
# ---------------------------------------------------------------------------

class WebSocketClient:
    """Minimal RFC 6455 client: handshake, masked send, frame receive.

    Only ``ws://`` URLs are accepted (CDP is a localhost plain-WS
    endpoint; ``wss://`` would need TLS and is out of scope).
    """

    def __init__(self, url: str, timeout: float = DEFAULT_TIMEOUT) -> None:
        parsed = urlparse(url)
        if parsed.scheme != "ws":
            raise CDPError(
                f"only ws:// URLs are supported (CDP localhost endpoint), "
                f"got scheme {parsed.scheme!r}"
            )
        if not parsed.hostname:
            raise CDPError(f"no host in WebSocket URL {url!r}")
        self.url = url
        self._host = parsed.hostname
        self._port = parsed.port or 80
        self._path = parsed.path or "/"
        if parsed.query:
            self._path += "?" + parsed.query
        self._timeout = timeout
        self._sock: socket.socket | None = None
        # Own receive buffer (Wave 3): socket.makefile() readers are
        # poisoned by a timeout ("cannot read from timed out object"),
        # which would break CDPClient.pump_event -- after a pump
        # timeout the next command could no longer read its response.
        # Parsing frames out of this buffer without consuming partial
        # frames makes a timeout resumable even mid-frame/mid-message.
        self._buf = bytearray()
        self._fragments: list[bytes] = []
        self._closed = False

    # -- connection ------------------------------------------------------

    def connect(self) -> "WebSocketClient":
        sock = socket.create_connection((self._host, self._port),
                                        timeout=self._timeout)
        sock.settimeout(self._timeout)
        self._sock = sock
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {self._path} HTTP/1.1\r\n"
            f"Host: {self._host}:{self._port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        sock.sendall(request.encode("ascii"))

        # Read the handshake header block into the receive buffer; any
        # frame bytes arriving in the same packet stay buffered.
        while b"\r\n\r\n" not in self._buf:
            if len(self._buf) > 65536:
                self.close()
                raise CDPError("WebSocket handshake headers too large")
            chunk = sock.recv(8192)
            if not chunk:
                self.close()
                raise CDPError("WebSocket connection closed during handshake")
            self._buf += chunk
        head, _, rest = bytes(self._buf).partition(b"\r\n\r\n")
        self._buf = bytearray(rest)
        lines = head.decode("latin-1").split("\r\n")
        status = lines[0].strip() if lines else ""
        if " 101" not in status:
            self.close()
            raise CDPError(f"WebSocket handshake refused: {status!r}")
        headers: dict[str, str] = {}
        for line in lines[1:]:
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()
        expected = base64.b64encode(
            hashlib.sha1((key + WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        if headers.get("sec-websocket-accept") != expected:
            self.close()
            raise CDPError(
                "WebSocket handshake failed: Sec-WebSocket-Accept mismatch "
                "(not a real RFC 6455 server, or MITM)"
            )
        return self

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._sock is not None:
                try:
                    self._send_frame(_OP_CLOSE, b"")
                except OSError:
                    pass
                self._sock.close()
        finally:
            self._sock = None
            self._buf = bytearray()
            self._fragments = []

    def __enter__(self) -> "WebSocketClient":
        return self.connect()

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def set_timeout(self, timeout: float) -> None:
        """Change the socket timeout (used by CDPClient.pump_event)."""
        self._timeout = timeout
        if self._sock is not None:
            self._sock.settimeout(timeout)

    # -- framing ---------------------------------------------------------

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._sock is None:
            raise CDPError("WebSocket is not connected")
        # Client frames MUST be masked (RFC 6455 section 5.3).
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])  # FIN + opcode
        if length < 126:
            header.append(0x80 | length)
        elif length <= 0xFFFF:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _try_parse_frame(self) -> tuple[bool, int, bytes] | None:
        """Parse one frame from the buffer, or None if incomplete.

        Nothing is consumed until the whole frame is present, so a
        socket timeout while waiting for the rest leaves the stream
        exactly where it was (see __init__ note).
        """
        buf = self._buf
        if len(buf) < 2:
            return None
        fin = bool(buf[0] & 0x80)
        opcode = buf[0] & 0x0F
        masked = bool(buf[1] & 0x80)
        length = buf[1] & 0x7F
        offset = 2
        if length == 126:
            if len(buf) < offset + 2:
                return None
            length = struct.unpack(">H", buf[offset:offset + 2])[0]
            offset += 2
        elif length == 127:
            if len(buf) < offset + 8:
                return None
            length = struct.unpack(">Q", buf[offset:offset + 8])[0]
            offset += 8
        if length > 64 * 1024 * 1024:  # screenshots are MBs, not GBs
            raise CDPError(f"WebSocket frame too large ({length} bytes)")
        mask = None
        if masked:
            if len(buf) < offset + 4:
                return None
            mask = bytes(buf[offset:offset + 4])
            offset += 4
        if len(buf) < offset + length:
            return None
        payload = bytes(buf[offset:offset + length])
        del buf[:offset + length]
        if mask is not None:  # servers must not mask, but tolerate it
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return fin, opcode, payload

    def _recv_frame(self) -> tuple[bool, int, bytes]:
        if self._sock is None:
            raise CDPError("WebSocket is not connected")
        while True:
            frame = self._try_parse_frame()
            if frame is not None:
                return frame
            chunk = self._sock.recv(65536)  # timeout propagates, resumable
            if not chunk:
                raise CDPError("WebSocket connection closed by peer")
            self._buf += chunk

    # -- messages --------------------------------------------------------

    def send_text(self, text: str) -> None:
        self._send_frame(_OP_TEXT, text.encode("utf-8"))

    def recv_text(self) -> str:
        """Receive one complete text message (reassembles fragments,
        answers pings with pongs, raises on close). Fragment state is
        kept on the instance so a timeout mid-message is resumable."""
        while True:
            fin, opcode, payload = self._recv_frame()
            if opcode == _OP_PING:
                self._send_frame(_OP_PONG, payload)
                continue
            if opcode == _OP_PONG:
                continue
            if opcode == _OP_CLOSE:
                raise CDPError("WebSocket closed by peer")
            if opcode in (_OP_TEXT, _OP_BINARY, _OP_CONTINUATION):
                self._fragments.append(payload)
                if fin:
                    message = b"".join(self._fragments).decode("utf-8")
                    self._fragments = []
                    return message
                continue
            raise CDPError(f"unknown WebSocket opcode {opcode}")


# ---------------------------------------------------------------------------
# CDP command layer
# ---------------------------------------------------------------------------

# Intent -> policy action kind. Anything not listed is treated as a plain
# reversible interaction (T1 draft-level: clicking/typing mutates page
# state but sends nothing by itself).
_INTENT_KINDS = {
    "send": "message_send",      # T2 approval
    "submit": "message_send",    # T2 approval (form submit == sending)
    "message": "message_send",   # T2
    "delete": "file_delete",     # T3 approval
    "pay": "payment",            # T4 never auto
    "purchase": "payment",       # T4
    "checkout": "payment",       # T4
}

# Obvious submit/send patterns inside Runtime.evaluate expressions.
_EVAL_GATED_RE = re.compile(
    r"\.submit\s*\(|requestSubmit\s*\(|\.send\s*\(|"
    r"fetch\s*\([^)]*method\s*:\s*['\"](?:POST|PUT|DELETE|PATCH)['\"]",
    re.IGNORECASE,
)


class CDPClient:
    """Chrome DevTools Protocol client over :class:`WebSocketClient`.

    Usage against a real Chrome (untested on this VM -- no Chrome here)::

        targets = discover_targets()          # http://127.0.0.1:9222/json
        page = next(t for t in targets if t["type"] == "page")
        with CDPClient(page["webSocketDebuggerUrl"]) as cdp:
            cdp.navigate("https://example.com")
            print(cdp.evaluate("document.title"))
    """

    def __init__(self, ws_url: str, timeout: float = DEFAULT_TIMEOUT,
                 policy: PolicyEngine | None = None) -> None:
        self._ws = WebSocketClient(ws_url, timeout=timeout)
        self._next_id = 0
        self._policy = policy or PolicyEngine()
        #: CDP events (messages with "method", no "id") seen while
        #: waiting for command responses, in arrival order.
        self.events: list[dict] = []

    def connect(self) -> "CDPClient":
        self._ws.connect()
        return self

    def close(self) -> None:
        self._ws.close()

    def __enter__(self) -> "CDPClient":
        return self.connect()

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # -- policy gate -----------------------------------------------------

    def _gate(self, intent: str | None, approved: bool, what: str) -> None:
        """Block send/submit/pay/delete-shaped actions without approval."""
        kind = _INTENT_KINDS.get((intent or "").strip().lower())
        if kind is None:
            return  # plain click/type/navigate: nothing sent by itself
        decision = self._policy.decide(
            {"kind": kind, "params": {}, "description": what})
        if decision["allowed"]:
            return
        # T5 (needs_approval=False, allowed=False) can never be unlocked;
        # T2/T3/T4 proceed only with explicit human approval given
        # outside the policy engine, per policy.py's contract.
        if approved and decision["needs_approval"]:
            return
        raise PolicyBlocked(decision, what)

    # -- raw command -----------------------------------------------------

    def call(self, method: str, params: dict | None = None) -> dict:
        """Send one CDP command, return its ``result`` dict.

        Interleaved events are collected into :attr:`events`. A CDP
        ``error`` response raises :class:`CDPError`.
        """
        self._next_id += 1
        msg_id = self._next_id
        self._ws.send_text(json.dumps(
            {"id": msg_id, "method": method, "params": params or {}}))
        while True:
            message = json.loads(self._ws.recv_text())
            if message.get("id") != msg_id:
                if "method" in message:
                    self.events.append(message)
                continue
            if "error" in message:
                err = message["error"]
                raise CDPError(
                    f"CDP {method} failed: {err.get('code')} "
                    f"{err.get('message')}")
            return message.get("result", {})

    def pump_event(self, timeout: float = 0.5) -> dict | None:
        """Wait up to *timeout* s for one unsolicited CDP event.

        Wave 3 addition: Network/Page events arrive asynchronously, not
        only interleaved with command responses, so callers need a way
        to collect them while no command is in flight. The event is
        appended to :attr:`events` and returned; ``None`` on timeout.
        Only call this when no command response is outstanding -- a
        stray response would be returned here instead of to ``call()``.
        A timeout is resumable even mid-frame/mid-message: the receive
        buffer and fragment state survive it (Wave 3 reader rewrite).
        """
        old_timeout = self._ws._timeout
        self._ws.set_timeout(timeout)
        try:
            message = json.loads(self._ws.recv_text())
        except (socket.timeout, TimeoutError):
            return None
        finally:
            self._ws.set_timeout(old_timeout)
        self.events.append(message)
        return message

    # -- high-level commands ---------------------------------------------

    def navigate(self, url: str) -> dict:
        """``Page.navigate`` -- returns {frameId, loaderId?, errorText?}."""
        result = self.call("Page.navigate", {"url": url})
        if result.get("errorText"):
            raise CDPError(f"navigation to {url!r} failed: "
                           f"{result['errorText']}")
        return result

    def evaluate(self, expression: str, *, approved: bool = False) -> Any:
        """``Runtime.evaluate`` -- returns the JS value (returnByValue).

        Expressions with an obvious submit/send pattern are policy-gated
        (see module docstring for the heuristic's limits).
        """
        if _EVAL_GATED_RE.search(expression):
            self._gate("submit", approved,
                       f"Runtime.evaluate with submit/send pattern: "
                       f"{expression[:80]!r}")
        result = self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
        })
        if "exceptionDetails" in result:
            detail = result["exceptionDetails"]
            text = (detail.get("exception") or {}).get("description") \
                or detail.get("text", "JS exception")
            raise CDPError(f"Runtime.evaluate raised: {text}")
        return (result.get("result") or {}).get("value")

    def query_selector(self, selector: str) -> int:
        """``DOM.getDocument`` + ``DOM.querySelector`` -> nodeId (0 = none)."""
        doc = self.call("DOM.getDocument", {"depth": 0})
        root_id = (doc.get("root") or {}).get("nodeId")
        if not root_id:
            raise CDPError("DOM.getDocument returned no root node")
        found = self.call("DOM.querySelector",
                          {"nodeId": root_id, "selector": selector})
        return int(found.get("nodeId", 0))

    def click(self, x: float, y: float, *, intent: str | None = None,
              approved: bool = False) -> None:
        """Mouse press+release at viewport coordinates.

        Pass ``intent="send"|"submit"|"pay"|"delete"`` when the click
        target does that thing (e.g. a Send button in a logged-in
        session); such clicks are policy-gated.
        """
        self._gate(intent, approved, f"click at ({x},{y}) intent={intent!r}")
        for event_type in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", {
                "type": event_type, "x": x, "y": y,
                "button": "left", "clickCount": 1,
            })

    def click_selector(self, selector: str, *, intent: str | None = None,
                       approved: bool = False) -> None:
        """Click the centre of the element matching ``selector``."""
        self._gate(intent, approved,
                   f"click_selector {selector!r} intent={intent!r}")
        rect = self.evaluate(
            "(() => { const el = document.querySelector("
            f"{json.dumps(selector)}); if (!el) return null; "
            "el.scrollIntoView({block: 'center'}); "
            "const r = el.getBoundingClientRect(); "
            "return {x: r.left + r.width / 2, y: r.top + r.height / 2}; })()"
        )
        if not rect:
            raise CDPError(f"no element matches selector {selector!r}")
        self.click(rect["x"], rect["y"])  # already gated above

    def type_text(self, text: str) -> None:
        """``Input.insertText`` into the currently focused element."""
        self.call("Input.insertText", {"text": text})

    def press_key(self, key: str, *, intent: str | None = None,
                  approved: bool = False) -> None:
        """``Input.dispatchKeyEvent`` keyDown+keyUp (e.g. "Enter", "Tab").

        Enter in a form/chat box usually submits/sends -- pass
        ``intent="submit"`` (or "send") there so the gate applies.
        """
        self._gate(intent, approved, f"press_key {key!r} intent={intent!r}")
        for event_type in ("keyDown", "keyUp"):
            self.call("Input.dispatchKeyEvent",
                      {"type": event_type, "key": key})

    def submit_form(self, selector: str = "form", *,
                    approved: bool = False) -> Any:
        """Submit the form matching ``selector``. Always policy-gated:
        submitting is sending (T2) and needs explicit human approval."""
        self._gate("submit", approved, f"submit_form {selector!r}")
        return self.evaluate(
            "(() => { const f = document.querySelector("
            f"{json.dumps(selector)}); if (!f) return 'not-found'; "
            "f.requestSubmit ? f.requestSubmit() : f.submit(); "
            "return 'submitted'; })()",
            approved=True,  # gate already passed above
        )


def discover_targets(base_url: str = "http://127.0.0.1:9222",
                     timeout: float = DEFAULT_TIMEOUT) -> list[dict]:
    """GET ``{base_url}/json`` -- list of debuggable targets.

    Each target dict carries ``webSocketDebuggerUrl`` for
    :class:`CDPClient`. Raises :class:`CDPError` if Chrome is not
    listening with ``--remote-debugging-port``.
    """
    url = base_url.rstrip("/") + "/json"
    try:
        with urlopen(url, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except OSError as exc:
        raise CDPError(
            f"cannot reach Chrome debugging endpoint {url} ({exc}); "
            f"start Chrome with --remote-debugging-port first"
        ) from exc
    if not isinstance(data, list):
        raise CDPError(f"unexpected /json payload from {url}: {type(data)}")
    return data
