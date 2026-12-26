"""Sarix overlay UI server — stdlib only, koi external dependency nahi.

Routes:
    GET  /            -> ui/overlay.html (standalone page)
    GET  /api/health  -> {"ok": True, "app": "Sarix"}
    POST /api/do      -> {"task": "..."} core se chalao (import guard);
                         core na ho / fail ho to sachha error, jhootha ok nahi.
    POST /api/stop    -> kill switch trip (module ho to file-based,
                         warna is process ke andar flag; jawab me sach).

Chalao:  python3 -m sarix.ui_server [port]     (default 8765)
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_NAME = "Sarix"
DEFAULT_PORT = 8765

_ROOT = Path(__file__).resolve().parent.parent  # ~/workspace/sarix
_OVERLAY_PATH = _ROOT / "ui" / "overlay.html"
_SANDBOX_DIR = _ROOT / "sandbox"
_KILLSWITCH_PATH = _SANDBOX_DIR / ".sarix-killswitch"

# Is process ka stop flag. /api/stop ke baad /api/do yahin ruk jata hai,
# chahe killswitch module abhi bana ho ya nahi.
_state_lock = threading.Lock()
_stopped = False


def _is_stopped() -> bool:
    with _state_lock:
        return _stopped


def _set_stopped(value: bool) -> None:
    global _stopped
    with _state_lock:
        _stopped = value


def _trip_killswitch() -> str:
    """Killswitch module ho to file trip karo; sach batao kya hua."""
    try:
        from .killswitch import KillSwitch
    except Exception as exc:  # module abhi nahi bana / import fail
        return f"killswitch module nahi mila ({type(exc).__name__}: {exc}); sirf server-process flag laga"
    try:
        _SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
        KillSwitch(str(_KILLSWITCH_PATH)).trip()
        return f"killswitch file trip hui: {_KILLSWITCH_PATH}"
    except Exception as exc:
        return f"killswitch trip fail ({type(exc).__name__}: {exc}); sirf server-process flag laga"


def _run_task(task: str) -> tuple[int, dict]:
    """Core import guard se task chalao. (status, payload) wapas."""
    if _is_stopped():
        return 200, {
            "ok": False,
            "task": task,
            "steps": [],
            "error": "kill switch tripped hai — task nahi chalega. Server restart / reset chahiye.",
            "summary": "Kill switch tripped — task roka gaya.",
        }
    try:
        from .core import SarixCore
    except Exception as exc:
        return 200, {
            "ok": False,
            "task": task,
            "steps": [],
            "error": f"core module available nahi hai ({type(exc).__name__}: {exc})",
            "summary": "Sarix core abhi available nahi — task chala hi nahi. "
                       "Overlay ka demo replay dekh sakte ho.",
        }
    try:
        _SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
        result = SarixCore(str(_SANDBOX_DIR)).do(task)
    except Exception as exc:
        return 200, {
            "ok": False,
            "task": task,
            "steps": [],
            "error": f"core fail hua ({type(exc).__name__}: {exc})",
            "summary": "Task core me fail hua — upar error dekho.",
        }
    if not isinstance(result, dict):
        return 200, {
            "ok": False,
            "task": task,
            "steps": [],
            "error": f"core ne dict nahi diya: {type(result).__name__}",
            "summary": "Core ka jawab samajh nahi aaya.",
        }
    result.setdefault("task", task)
    result.setdefault("steps", [])
    result.setdefault("ok", False)
    return 200, result


class _Handler(BaseHTTPRequestHandler):
    server_version = "Sarix/0.1"

    # -- helpers ---------------------------------------------------------
    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict | None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        pass  # test/terminal saaf rakho

    # -- routes ----------------------------------------------------------
    def do_GET(self):  # noqa: N802 - stdlib naam
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html", "/overlay.html"):
            try:
                body = _OVERLAY_PATH.read_bytes()
            except OSError as exc:
                self._send_json(500, {"ok": False,
                                      "error": f"overlay.html nahi mili: {exc}"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/api/health":
            self._send_json(200, {"ok": True, "app": APP_NAME})
        else:
            self._send_json(404, {"ok": False, "error": f"route nahi hai: {path}"})

    def do_POST(self):  # noqa: N802 - stdlib naam
        path = self.path.split("?", 1)[0]
        if path == "/api/do":
            data = self._read_json()
            if data is None:
                self._send_json(400, {"ok": False, "error": "JSON body galat hai"})
                return
            task = str(data.get("task") or "").strip()
            if not task:
                self._send_json(400, {"ok": False, "error": "task khaali hai"})
                return
            status, payload = _run_task(task)
            self._send_json(status, payload)
        elif path == "/api/stop":
            self._read_json()  # body ho to padh lo, zaroori nahi
            _set_stopped(True)
            detail = _trip_killswitch()
            self._send_json(200, {
                "ok": True,
                "stopped": True,
                "summary": f"Kill switch tripped. {detail}",
            })
        else:
            self._send_json(404, {"ok": False, "error": f"route nahi hai: {path}"})


def make_server(port: int = DEFAULT_PORT, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    """Server banao bina chalaye (test port=0 ephemeral use karta hai)."""
    return ThreadingHTTPServer((host, port), _Handler)


def serve(port: int = DEFAULT_PORT, host: str = "127.0.0.1") -> None:
    """Overlay server chalao (blocking). Ctrl+C se band."""
    server = make_server(port=port, host=host)
    actual = server.server_address[1]
    print(f"Sarix overlay: http://{host}:{actual}/  (Ctrl+C band karne ke liye)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    import sys

    _port = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PORT
    serve(port=_port)
