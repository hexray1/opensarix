"""Sarix CDP deep domains (Wave 3, Lane 3): screenshot / PDF / network /
DOM snapshot + live logged-in-session (login-page) gate.

Built on the Wave 2 client in :mod:`sarix.cdp` (RFC 6455 WebSocket +
``Page.navigate`` / ``Runtime.evaluate`` / click / type / form, with the
intent policy gate). :class:`DeepCDPClient` subclasses it and adds:

- ``Page.captureScreenshot``  -- :meth:`DeepCDPClient.capture_screenshot`
  (png/jpeg/webp, optional clip, base64 decoded + magic-byte checked)
- ``Page.printToPDF``         -- :meth:`DeepCDPClient.print_to_pdf`
  (``transferMode=ReturnAsBase64``, ``%PDF`` magic checked)
- ``Network.enable`` + request log -- :meth:`DeepCDPClient.network_enable`,
  :class:`NetworkLog` fed from ``Network.requestWillBeSent`` /
  ``responseReceived`` / ``loadingFinished`` / ``loadingFailed`` events,
  whether they arrive interleaved with a command response or are pumped
  while idle (:meth:`DeepCDPClient.pump_events` / ``wait_for_event``).
- ``DOMSnapshot.captureSnapshot`` -- :meth:`DeepCDPClient.dom_snapshot`
  (secret-masked strings + node/document summary)
- **Login gate (live logic)**: before any *interaction* (click, type,
  key press, form submit, ``guarded_evaluate``) the current page is
  probed fresh via ``Runtime.evaluate``. A visible password field, an
  OTP field, or a login form / login URL with a username-or-email field
  means: block the action, send nothing, and raise
  :class:`LoginGateBlocked` carrying a T2 policy decision
  (``message_send`` -- submitting credentials *is* sending) plus the
  detection reasons, so the caller can ask the human for approval.
  ``approved=True`` (explicit human approval, outside the policy
  engine, exactly as policy.py requires) lets that one action through
  and is recorded in ``login_approvals``. If the probe itself fails,
  the gate fails closed: interaction is blocked unless approved.

Read-only capture (navigate, screenshot, PDF, DOM snapshot, network
log) is deliberately NOT login-blocked: the operator needs to *see*
the login page to ask for approval, and navigating away must always
work. Treat screenshots of a login page as sensitive anyway -- a typed
username may be visible.

Network-log privacy: ``Authorization`` / ``Cookie`` / api-key / token /
session headers and sensitive URL query values are redacted, URL
fragments and userinfo are dropped, and request post-data is never
stored (only ``has_post_data``); ``Network.enable`` is also sent with
``maxPostDataSize=0`` so Chrome does not include post-data in events.

What this module does NOT do (no fake capability)
-------------------------------------------------
- **Asli Chrome untested**: this VM has no Chrome/Chromium binary
  (re-checked 2026-12-26), so everything here is verified only against
  a fake CDP server (stdlib socket/thread) in
  ``tests/test_cdp_deep.py`` -- protocol shapes, event ingestion,
  redaction, and gate logic. Real-Chrome behaviour (event ordering and
  timing, screenshot/PDF rendering, DOMSnapshot payload shape on real
  pages, ``--remote-debugging-port`` quirks) is NOT verified yet. See
  ``docs/CDP-DEEP.md`` for the manual real-Chrome checklist.
- The login probe is a heuristic over the live DOM, not a proof: a
  login rendered in a cross-origin iframe, canvas, or shadow DOM the
  probe cannot see will not be detected. The Wave 2 intent gate
  (send/submit/pay/delete) still applies underneath.
- ``evaluate()`` inherited from Wave 2 remains powerful arbitrary JS;
  only its obvious submit/send patterns are gated there. Use
  :meth:`DeepCDPClient.guarded_evaluate` when the expression mutates
  the page or could submit credentials.

Python 3.12, standard library only.
"""

from __future__ import annotations

import base64
import binascii
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sarix.cdp import CDPClient, CDPError, PolicyBlocked
from sarix.policy import PolicyEngine, mask_secrets

__all__ = [
    "DeepCDPClient",
    "NetworkLog",
    "LoginAssessment",
    "LoginGateBlocked",
    "DomSnapshot",
    "assess_login_state",
    "redact_url",
    "redact_headers",
    "LOGIN_PROBE_JS",
]

_REDACTED = "***REDACTED***"
_SENSITIVE_HEADER_RE = re.compile(
    r"authorization|cookie|api[-_]?key|access[-_]?token|auth|token|"
    r"secret|password|session|credential", re.IGNORECASE)
_SENSITIVE_QUERY_RE = re.compile(
    r"token|secret|password|passwd|pwd|api[-_]?key|auth|session|"
    r"credential|otp|code$", re.IGNORECASE)
_LOGIN_WORD_RE = re.compile(
    r"log[\s_-]?in|sign[\s_-]?in|sign[\s_-]?on|authenticate|"
    r"\bsso\b|\boauth\b", re.IGNORECASE)
_LOGIN_PATH_RE = re.compile(
    r"/(?:log[\s_-]?in|sign[\s_-]?in|sign[\s_-]?on|auth(?:enticate)?|"
    r"oauth2?|sso|account/login|users/sign_in)(?:/|$)", re.IGNORECASE)

# Live-DOM probe. Returns only counts/shapes -- never field values, so a
# typed password/username can never leak through the probe result.
LOGIN_PROBE_JS = """(() => {
  const vis = el => !!(el && !el.disabled && el.getClientRects().length &&
    getComputedStyle(el).visibility !== 'hidden' &&
    getComputedStyle(el).display !== 'none');
  const count = sel => [...document.querySelectorAll(sel)].filter(vis).length;
  const forms = [...document.forms].map(f => ({
    action: f.action || '', id: f.id || '', name: f.name || '',
    className: String(f.className || ''),
    hasPassword: !!f.querySelector('input[type="password"]'),
    hasUsername: !!f.querySelector(
      'input[type="email"],input[autocomplete="username"],' +
      'input[autocomplete="email"]')
  }));
  return {
    url: location.href, title: document.title || '',
    passwordFieldCount: count('input[type="password"]'),
    otpFieldCount: count('input[autocomplete="one-time-code"],' +
      'input[name*="otp" i],input[id*="otp" i]'),
    usernameFieldCount: count(
      'input[autocomplete="username"],input[autocomplete="email"],' +
      'input[type="email"],input[name*="user" i],input[name*="email" i],' +
      'input[id*="user" i],input[id*="email" i]'),
    forms: forms,
    bodyTextSample: document.body ? document.body.innerText.slice(0, 500) : ''
  };
})()"""


# ---------------------------------------------------------------------------
# Redaction helpers (network log must never carry credentials)
# ---------------------------------------------------------------------------

def redact_url(url: Any) -> str:
    """URL safe for a log: userinfo + fragment dropped, sensitive query
    values redacted, secret-shaped substrings masked."""
    if not isinstance(url, str) or not url:
        return ""
    try:
        parts = urlparse(url)
    except ValueError:
        return mask_secrets(url)
    netloc = parts.hostname or ""
    if parts.port:
        netloc += f":{parts.port}"
    # Mask per-value, never the assembled URL: mask_secrets on
    # "token=***REDACTED***&x=1" would eat "&x=1" as part of the value.
    query = urlencode([
        (k, _REDACTED if _SENSITIVE_QUERY_RE.search(k)
         else mask_secrets(v))
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
    ], safe="*")  # keep ***REDACTED*** readable, not %2A%2A%2A
    return urlunparse((parts.scheme, netloc, mask_secrets(parts.path),
                       "", query, ""))


def redact_headers(headers: Any) -> dict:
    """Header dict with credential-bearing values redacted."""
    if not isinstance(headers, dict):
        return {}
    out = {}
    for name, value in headers.items():
        if _SENSITIVE_HEADER_RE.search(str(name)):
            out[str(name)] = _REDACTED
        else:
            out[str(name)] = mask_secrets(str(value))[:500]
    return out


# ---------------------------------------------------------------------------
# Login-page assessment (pure, unit-testable)
# ---------------------------------------------------------------------------

@dataclass
class LoginAssessment:
    is_login_page: bool
    reasons: list[str] = field(default_factory=list)
    confidence: str = "none"          # high | medium | none | unknown
    url: str = ""                     # redacted
    password_field_count: int = 0
    otp_field_count: int = 0
    username_field_count: int = 0

    def to_dict(self) -> dict:
        return {
            "is_login_page": self.is_login_page,
            "reasons": list(self.reasons),
            "confidence": self.confidence,
            "url": self.url,
            "password_field_count": self.password_field_count,
            "otp_field_count": self.otp_field_count,
            "username_field_count": self.username_field_count,
        }


def assess_login_state(probe: Any) -> LoginAssessment:
    """Classify a :data:`LOGIN_PROBE_JS` result (or any dict of the same
    shape). Pure function: no I/O, deterministic.

    Rules: a visible password or OTP field is a credential page, full
    stop (this also gates change-password screens -- correct, they take
    credentials too). Otherwise a login URL / login form only counts
    together with a username-or-email field, so an article *about*
    logging in, or a bare ``/login`` redirect stub with no fields, is
    not gated.
    """
    if not isinstance(probe, dict):
        return LoginAssessment(
            is_login_page=True, confidence="unknown",
            reasons=[f"login probe returned no usable state "
                     f"({type(probe).__name__}); fail-closed"])
    url = redact_url(probe.get("url", ""))
    passwords = int(probe.get("passwordFieldCount") or 0)
    otps = int(probe.get("otpFieldCount") or 0)
    usernames = int(probe.get("usernameFieldCount") or 0)
    reasons: list[str] = []

    forms = probe.get("forms") if isinstance(probe.get("forms"), list) else []
    login_form = False
    for form in forms:
        if not isinstance(form, dict):
            continue
        descriptor = " ".join(str(form.get(k, "")) for k in
                              ("action", "id", "name", "className"))
        if form.get("hasPassword"):
            login_form = True
            reasons.append("form contains a password field")
        elif _LOGIN_WORD_RE.search(descriptor):
            login_form = True
            reasons.append("form action/id/name looks like a login form")

    path = urlparse(url).path if url else ""
    url_login = bool(_LOGIN_PATH_RE.search(path))
    if url_login:
        reasons.append(f"URL path {path!r} is a login/auth path")
    text = f"{probe.get('title', '')} {probe.get('bodyTextSample', '')}"
    text_login = bool(_LOGIN_WORD_RE.search(str(text)))
    if passwords:
        reasons.append(f"{passwords} visible password field(s)")
    if otps:
        reasons.append(f"{otps} visible OTP field(s)")
    if usernames:
        reasons.append(f"{usernames} username/email field(s)")

    if passwords or otps:
        is_login, confidence = True, "high"
    elif usernames and (login_form or url_login):
        is_login, confidence = True, "medium"   # email-first / SSO step
    elif usernames and text_login and login_form:
        is_login, confidence = True, "medium"
    else:
        is_login, confidence = False, "none"
        reasons = [] if not (url_login or login_form) else [
            r for r in reasons if "username" not in r]
    return LoginAssessment(
        is_login_page=is_login, reasons=reasons, confidence=confidence,
        url=url, password_field_count=passwords, otp_field_count=otps,
        username_field_count=usernames)


class LoginGateBlocked(PolicyBlocked):
    """Interaction blocked because the page is a login/credential page.

    Carries the T2 policy ``decision`` and the :class:`LoginAssessment`
    so the caller can show the human exactly why approval is being
    asked. Nothing was sent over the wire for the blocked action
    (only the read-only probe).
    """

    def __init__(self, decision: dict, assessment: LoginAssessment,
                 what: str) -> None:
        self.assessment = assessment
        super().__init__(decision, what)
        self.args = (
            f"{what} blocked by login gate on {assessment.url or 'page'} "
            f"({'; '.join(assessment.reasons) or 'credential page'}): "
            f"explicit human approval required before interacting with a "
            f"login page (policy tier {decision.get('tier')}); "
            f"pass approved=True only after that approval",)


# ---------------------------------------------------------------------------
# Network log
# ---------------------------------------------------------------------------

class NetworkLog:
    """Ordered per-request log built from Network domain events.

    Entries are keyed by ``requestId``; events for an unknown id (log
    started mid-load) create a stub entry rather than being dropped.
    Credentials never land here: see module docstring.
    """

    def __init__(self) -> None:
        self._entries: dict[str, dict] = {}
        self._order: list[str] = []

    def _entry(self, request_id: str) -> dict:
        if request_id not in self._entries:
            self._entries[request_id] = {
                "request_id": request_id, "url": "", "method": "",
                "type": "", "status": None, "mime_type": "",
                "encoded_data_length": None, "finished": False,
                "failed": False, "error_text": "", "has_post_data": False,
                "request_headers": {}, "response_headers": {},
                "timestamp": None, "wall_time": None,
            }
            self._order.append(request_id)
        return self._entries[request_id]

    def ingest(self, event: Any) -> bool:
        """Consume one CDP event; True if it was a Network event."""
        if not isinstance(event, dict):
            return False
        method = event.get("method", "")
        if not str(method).startswith("Network."):
            return False
        params = event.get("params") or {}
        request_id = str(params.get("requestId", ""))
        if not request_id:
            return True
        entry = self._entry(request_id)
        if params.get("type"):
            entry["type"] = params["type"]
        if method == "Network.requestWillBeSent":
            request = params.get("request") or {}
            entry["url"] = redact_url(request.get("url", ""))
            entry["method"] = request.get("method", "")
            entry["request_headers"] = redact_headers(request.get("headers"))
            entry["has_post_data"] = bool(request.get("hasPostData")
                                          or request.get("postData"))
            entry["timestamp"] = params.get("timestamp")
            entry["wall_time"] = params.get("wallTime")
        elif method == "Network.responseReceived":
            response = params.get("response") or {}
            if response.get("url"):
                entry["url"] = redact_url(response["url"])
            entry["status"] = response.get("status")
            entry["mime_type"] = response.get("mimeType", "")
            entry["response_headers"] = redact_headers(
                response.get("headers"))
        elif method == "Network.loadingFinished":
            entry["finished"] = True
            entry["encoded_data_length"] = params.get("encodedDataLength")
        elif method == "Network.loadingFailed":
            entry["failed"] = True
            entry["error_text"] = str(params.get("errorText", ""))[:200]
        return True

    def entries(self) -> list[dict]:
        return [dict(self._entries[rid]) for rid in self._order]

    def clear(self) -> None:
        self._entries.clear()
        self._order.clear()

    def summary(self) -> dict:
        entries = self.entries()
        by_status: dict[str, int] = {}
        by_method: dict[str, int] = {}
        by_type: dict[str, int] = {}
        for e in entries:
            if isinstance(e["status"], int):
                klass = f"{e['status'] // 100}xx"
                by_status[klass] = by_status.get(klass, 0) + 1
            if e["method"]:
                by_method[e["method"]] = by_method.get(e["method"], 0) + 1
            if e["type"]:
                by_type[e["type"]] = by_type.get(e["type"], 0) + 1
        return {
            "total": len(entries),
            "finished": sum(1 for e in entries if e["finished"]),
            "failed": sum(1 for e in entries if e["failed"]),
            "by_status_class": by_status,
            "by_method": by_method,
            "by_type": by_type,
        }


@dataclass
class DomSnapshot:
    raw: dict                 # scrubbed DOMSnapshot.captureSnapshot result
    summary: dict             # documents / nodes / strings / layout counts


def _scrub(obj: Any) -> Any:
    if isinstance(obj, str):
        return mask_secrets(obj)
    if isinstance(obj, list):
        return [_scrub(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _scrub(v) for k, v in obj.items()}
    return obj


def _decode_base64(data: Any, what: str) -> bytes:
    if not isinstance(data, str) or not data:
        raise CDPError(f"{what}: CDP result carried no base64 data")
    try:
        return base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CDPError(f"{what}: invalid base64 in CDP result ({exc})") from exc


def _save(data: bytes, save_to: str | Path | None) -> None:
    if save_to is not None:
        Path(save_to).write_bytes(data)  # overwrites; parent must exist


# ---------------------------------------------------------------------------
# Deep client
# ---------------------------------------------------------------------------

class DeepCDPClient(CDPClient):
    """Wave 2 client + screenshot/PDF/network/DOM-snapshot + login gate."""

    def __init__(self, ws_url: str, timeout: float = 10.0,
                 policy: PolicyEngine | None = None) -> None:
        super().__init__(ws_url, timeout=timeout, policy=policy)
        self.network_log = NetworkLog()
        #: Non-Network events seen (Page.loadEventFired etc.), in order.
        self.other_events: list[dict] = []
        #: One record per approved login-page interaction.
        self.login_approvals: list[dict] = []
        self._guard_depth = 0

    # -- event plumbing ---------------------------------------------------

    def _ingest_pending(self) -> None:
        pending, self.events = self.events, []
        for event in pending:
            if not self.network_log.ingest(event):
                self.other_events.append(event)

    def call(self, method: str, params: dict | None = None) -> dict:
        result = super().call(method, params)
        self._ingest_pending()   # events interleaved before the response
        return result

    def pump_events(self, timeout: float = 0.5,
                    max_events: int = 100) -> list[dict]:
        """Collect asynchronous events for up to *timeout* seconds.

        Network events go to :attr:`network_log`; everything pumped is
        also returned. Returns early once *max_events* is reached;
        returns ``[]`` if nothing arrives within *timeout*.
        """
        pumped: list[dict] = []
        deadline = time.monotonic() + timeout
        while len(pumped) < max_events:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            event = self.pump_event(timeout=remaining)
            if event is None:
                break
            self._ingest_pending()
            pumped.append(event)
        return pumped

    def wait_for_event(self, method: str, timeout: float = 5.0) -> dict:
        """Wait for a CDP event by method name (e.g. Page.loadEventFired).

        Already-buffered events count. Network events seen meanwhile
        are ingested into the log. Raises :class:`CDPError` on timeout.
        """
        deadline = time.monotonic() + timeout
        while True:
            for i, event in enumerate(self.other_events):
                if event.get("method") == method:
                    return self.other_events.pop(i)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CDPError(
                    f"timed out after {timeout}s waiting for {method}")
            if self.pump_event(timeout=remaining) is None:
                raise CDPError(
                    f"timed out after {timeout}s waiting for {method}")
            self._ingest_pending()

    # -- domain enable ------------------------------------------------------

    def page_enable(self) -> dict:
        return self.call("Page.enable")

    def network_enable(self, max_total_buffer_size: int = 10_000_000,
                       max_resource_buffer_size: int = 5_000_000) -> dict:
        """``Network.enable``; ``maxPostDataSize=0`` keeps post-data
        (which may carry credentials) out of events entirely."""
        return self.call("Network.enable", {
            "maxTotalBufferSize": max_total_buffer_size,
            "maxResourceBufferSize": max_resource_buffer_size,
            "maxPostDataSize": 0,
        })

    def network_disable(self) -> dict:
        return self.call("Network.disable")

    def dom_enable(self) -> dict:
        return self.call("DOM.enable")

    def enable_domains(self) -> dict:
        """Page + Network + DOM, in that order. Call before navigate
        so no network events are missed."""
        return {
            "Page.enable": self.page_enable(),
            "Network.enable": self.network_enable(),
            "DOM.enable": self.dom_enable(),
        }

    # -- screenshot / PDF / DOM snapshot (read-only capture) ---------------

    def capture_screenshot(self, format: str = "png",
                           quality: int | None = None,
                           clip: dict | None = None,
                           capture_beyond_viewport: bool = False,
                           from_surface: bool = True,
                           save_to: str | Path | None = None) -> bytes:
        """``Page.captureScreenshot`` -> decoded image bytes.

        Magic bytes are checked against *format*; a mismatch (or bad
        base64) raises :class:`CDPError` instead of returning junk.
        """
        fmt = format.lower()
        if fmt not in ("png", "jpeg", "webp"):
            raise CDPError(f"screenshot format must be png/jpeg/webp, "
                           f"got {format!r}")
        params: dict[str, Any] = {
            "format": fmt, "fromSurface": from_surface,
            "captureBeyondViewport": capture_beyond_viewport,
        }
        if quality is not None:
            if fmt == "png":
                raise CDPError("screenshot quality applies to jpeg/webp only")
            if not 0 <= quality <= 100:
                raise CDPError(f"screenshot quality must be 0-100, "
                               f"got {quality}")
            params["quality"] = quality
        if clip is not None:
            for key in ("x", "y", "width", "height"):
                if key not in clip:
                    raise CDPError(f"screenshot clip missing {key!r}")
            if clip["width"] <= 0 or clip["height"] <= 0:
                raise CDPError("screenshot clip width/height must be > 0")
            params["clip"] = {
                "x": clip["x"], "y": clip["y"],
                "width": clip["width"], "height": clip["height"],
                "scale": clip.get("scale", 1),
            }
            if params["clip"]["scale"] <= 0:
                raise CDPError("screenshot clip scale must be > 0")
        result = self.call("Page.captureScreenshot", params)
        data = _decode_base64(result.get("data"), "Page.captureScreenshot")
        magic_ok = (
            (fmt == "png" and data.startswith(b"\x89PNG\r\n\x1a\n")) or
            (fmt == "jpeg" and data.startswith(b"\xff\xd8")) or
            (fmt == "webp" and data[:4] == b"RIFF" and data[8:12] == b"WEBP"))
        if not magic_ok:
            raise CDPError(
                f"Page.captureScreenshot returned non-{fmt} bytes "
                f"(starts {data[:8]!r}); refusing to hand back junk")
        _save(data, save_to)
        return data

    def print_to_pdf(self, landscape: bool = False,
                     print_background: bool = True,
                     scale: float = 1.0,
                     paper_width: float = 8.5, paper_height: float = 11.0,
                     margin_top: float = 0.4, margin_bottom: float = 0.4,
                     margin_left: float = 0.4, margin_right: float = 0.4,
                     page_ranges: str = "",
                     prefer_css_page_size: bool = False,
                     save_to: str | Path | None = None) -> bytes:
        """``Page.printToPDF`` (base64 transfer) -> PDF bytes, ``%PDF``
        magic checked. Paper/margins are in inches, per CDP."""
        if not 0.1 <= scale <= 2.0:
            raise CDPError(f"printToPDF scale must be 0.1-2.0, got {scale}")
        if paper_width <= 0 or paper_height <= 0:
            raise CDPError("printToPDF paper width/height must be > 0")
        if min(margin_top, margin_bottom, margin_left, margin_right) < 0:
            raise CDPError("printToPDF margins must be >= 0")
        result = self.call("Page.printToPDF", {
            "landscape": landscape,
            "displayHeaderFooter": False,
            "printBackground": print_background,
            "scale": scale,
            "paperWidth": paper_width, "paperHeight": paper_height,
            "marginTop": margin_top, "marginBottom": margin_bottom,
            "marginLeft": margin_left, "marginRight": margin_right,
            "pageRanges": page_ranges,
            "preferCSSPageSize": prefer_css_page_size,
            "transferMode": "ReturnAsBase64",
        })
        data = _decode_base64(result.get("data"), "Page.printToPDF")
        if not data.startswith(b"%PDF"):
            raise CDPError(
                f"Page.printToPDF returned non-PDF bytes "
                f"(starts {data[:8]!r}); refusing to hand back junk")
        _save(data, save_to)
        return data

    def dom_snapshot(self, computed_styles: list[str] | None = None,
                     include_dom_rects: bool = True,
                     include_paint_order: bool = False) -> DomSnapshot:
        """``DOMSnapshot.captureSnapshot`` -> scrubbed raw + summary.

        Strings are secret-masked before return: a snapshot of a
        logged-in page can contain tokens rendered into the DOM.
        """
        result = self.call("DOMSnapshot.captureSnapshot", {
            "computedStyles": computed_styles or [],
            "includeDOMRects": include_dom_rects,
            "includePaintOrder": include_paint_order,
        })
        documents = result.get("documents")
        strings = result.get("strings")
        if not isinstance(documents, list) or not isinstance(strings, list):
            raise CDPError("DOMSnapshot.captureSnapshot result missing "
                           "documents/strings lists")
        nodes = layout = 0
        for doc in documents:
            if isinstance(doc, dict):
                node_names = (doc.get("nodes") or {}).get("nodeName")
                if isinstance(node_names, list):
                    nodes += len(node_names)
                layout_nodes = (doc.get("layout") or {}).get("nodeIndex")
                if isinstance(layout_nodes, list):
                    layout += len(layout_nodes)
        summary = {"documents": len(documents), "nodes": nodes,
                   "strings": len(strings), "layout_nodes": layout}
        return DomSnapshot(raw=_scrub(result), summary=summary)

    # -- login gate ---------------------------------------------------------

    def probe_login_state(self) -> LoginAssessment:
        """Fresh live-DOM probe -> assessment. Read-only; the probe
        returns counts/shapes only, never field values."""
        return assess_login_state(self.evaluate(LOGIN_PROBE_JS))

    def guard_interaction(self, what: str, *,
                          approved: bool = False) -> LoginAssessment:
        """Block *what* if the current page is a login/credential page.

        Raises :class:`LoginGateBlocked` (T2 decision + reasons) unless
        *approved* -- explicit human approval given outside the policy
        engine. Probe failure fails closed. Returns the assessment
        when the action may proceed.
        """
        if self._guard_depth > 0:
            return LoginAssessment(is_login_page=False,
                                   reasons=["already guarded by caller"])
        try:
            assessment = self.probe_login_state()
        except CDPError as exc:
            assessment = LoginAssessment(
                is_login_page=True, confidence="unknown",
                reasons=[f"login probe failed ({exc}); fail-closed"])
        if not assessment.is_login_page:
            return assessment
        decision = self._policy.decide({
            "kind": "message_send", "params": {},
            "description": f"{what} on login page {assessment.url}"})
        if approved and decision["needs_approval"]:
            self.login_approvals.append({
                "what": what, "url": assessment.url,
                "reasons": list(assessment.reasons)})
            return assessment
        raise LoginGateBlocked(decision, assessment, what)

    @contextmanager
    def _guarded_once(self, what: str, approved: bool) -> Iterator[None]:
        """Probe once, then let nested interaction calls (click_selector
        -> click) proceed without re-probing the same page state."""
        self.guard_interaction(what, approved=approved)
        self._guard_depth += 1
        try:
            yield
        finally:
            self._guard_depth -= 1

    # Interaction overrides: same signatures as Wave 2 (+ approved on
    # type_text), but every one is login-gated first. The Wave 2 intent
    # gate still runs inside super() afterwards.
    def click(self, x: float, y: float, *, intent: str | None = None,
              approved: bool = False) -> None:
        with self._guarded_once(f"click at ({x},{y})", approved):
            super().click(x, y, intent=intent, approved=approved)

    def click_selector(self, selector: str, *, intent: str | None = None,
                       approved: bool = False) -> None:
        with self._guarded_once(f"click_selector {selector!r}", approved):
            super().click_selector(selector, intent=intent,
                                   approved=approved)

    def type_text(self, text: str, *, approved: bool = False) -> None:
        # Never put the typed text in the gate message: on a login page
        # it may be the password itself. Length only.
        with self._guarded_once(f"type_text ({len(text)} chars)", approved):
            super().type_text(text)

    def press_key(self, key: str, *, intent: str | None = None,
                   approved: bool = False) -> None:
        with self._guarded_once(f"press_key {key!r}", approved):
            super().press_key(key, intent=intent, approved=approved)

    def submit_form(self, selector: str = "form", *,
                    approved: bool = False) -> Any:
        with self._guarded_once(f"submit_form {selector!r}", approved):
            return super().submit_form(selector, approved=approved)

    def guarded_evaluate(self, expression: str, *,
                         approved: bool = False) -> Any:
        """``Runtime.evaluate`` for expressions that mutate the page:
        login-gated first, then Wave 2's submit/send pattern gate."""
        with self._guarded_once("guarded_evaluate", approved):
            return super().evaluate(expression, approved=approved)

    # -- convenience flow ---------------------------------------------------

    def capture_page(self, url: str, *, pump_timeout: float = 0.5) -> dict:
        """Enable domains -> navigate -> pump events -> screenshot +
        PDF + DOM snapshot + login assessment, in one call.

        Returns bytes for screenshot/pdf (caller saves them), the
        network summary + entries, DOM summary, and the login
        assessment of the landed page. Read-only: safe on a login page
        (assessment flags it; interaction stays gated).
        """
        self.enable_domains()
        navigation = self.navigate(url)
        self.pump_events(timeout=pump_timeout)
        screenshot = self.capture_screenshot()
        pdf = self.print_to_pdf()
        snapshot = self.dom_snapshot()
        return {
            "url": url,
            "navigation": navigation,
            "screenshot_png": screenshot,
            "pdf": pdf,
            "dom_summary": snapshot.summary,
            "network_summary": self.network_log.summary(),
            "network_entries": self.network_log.entries(),
            "login": self.probe_login_state().to_dict(),
        }
