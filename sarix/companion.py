"""Sarix Android/phone companion — local web remote, stdlib only.

Phone browser me khulne wala companion: approval card approve/reject,
kill switch, voice-text (Hinglish) command ka intent result, aur status.
Operator (asli kaam karne wala) desktop par rehta hai; phone sirf remote
hai. Isiliye companion khud koi action execute NAHI karta — approval ka
faisla record hota hai, execution core ka kaam hai (policy dobara check
karke). Ek hi exception: "ruk / band karo" intent aur kill-switch button
kill switch trip karte hain, kyunki rukna hamesha safe hai.

Security seema (sach, bada karke):
- Default bind sirf 127.0.0.1. LAN (phone se kholna hai to) explicit
  ``allow_lan=True`` / ``--allow-lan`` ke bina server start hi nahi hota.
  LAN par plain HTTP hai — token aur approval traffic usi Wi-Fi par
  padha ja sakta hai. Sirf apne bharose wale ghar ke network par, kabhi
  public Wi-Fi / port-forward / internet par nahi. Tailscale/VPN ya
  HTTPS reverse proxy behtar hai (docs/ANDROID-COMPANION.md).
- Har /api/* route token maangta hai: ``Authorization: Bearer <token>``
  ya ``X-Sarix-Token: <token>``. Token bina / galat token par 401.
  Query string (?token=) jaan-bujh kar support nahi — URL history aur
  log me leak hota hai. Sirf static HTML shell bina token khulta hai
  (usme koi data ya secret nahi hai; token wahin type hota hai).
- Token env ``SARIX_COMPANION_TOKEN`` ya token file
  (``SARIX_COMPANION_TOKEN_FILE`` / ``--token-file``, default
  ``~/.sarix/companion-token`` agar maujood ho) se aata hai. Token kabhi
  print, log, audit ya response me nahi jata. Token na mile to server
  fail-closed hai: start hi nahi hota (khula server kabhi nahi).
- Approval sirf ``pending`` item par hota hai; doosri baar faisla 409,
  unknown id 404, expire ho chuka item bhi 409.
- Har security event sarix.audit hash-chain log me jata hai. Audit likh
  na paye to approval create/decide aur kill-switch *reset* fail-closed
  ruk jate hain; kill-switch *trip* audit fail hone par bhi hota hai
  (rukna kabhi audit ke peeche nahi rukega), jawab me audit_ok sach
  batata hai.
- Command ka raw text audit me nahi jata (sirf intent + lambai), taaki
  private baat log me na pade. Mic browser ka speech service use kar
  sakta hai (Chrome me audio Google tak ja sakta hai) — UI me warning hai.

Chalao:
    python3 -m sarix.companion --init-token-file ~/.sarix/companion-token
    python3 -m sarix.companion --host 0.0.0.0 --allow-lan   # phone ke liye
    python3 -m sarix.companion                               # sirf localhost

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import os
import re
import secrets
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

try:  # package import (normal) / direct module import (fallback)
    from . import audit as _audit_mod
    from . import intent as _intent_mod
    from . import killswitch as _killswitch_mod
except ImportError:  # pragma: no cover
    try:
        import audit as _audit_mod  # type: ignore
        import intent as _intent_mod  # type: ignore
        import killswitch as _killswitch_mod  # type: ignore
    except ImportError:  # pragma: no cover - module gayab ho to sach
        _audit_mod = None  # type: ignore
        _intent_mod = None  # type: ignore
        _killswitch_mod = None  # type: ignore

__all__ = [
    "ApprovalConflict",
    "ApprovalNotFound",
    "ApprovalQueue",
    "CompanionApp",
    "CompanionError",
    "CompanionServer",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "TOKEN_ENV",
    "TOKEN_FILE_ENV",
    "generate_token_file",
    "is_loopback_host",
    "load_token",
    "main",
    "make_server",
    "serve",
]

APP_NAME = "Sarix"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8766  # overlay ui_server 8765 hai; companion usse alag
TOKEN_ENV = "SARIX_COMPANION_TOKEN"
TOKEN_FILE_ENV = "SARIX_COMPANION_TOKEN_FILE"
_MIN_TOKEN_LEN = 16
_MAX_TOKEN_LEN = 512
_MAX_BODY_BYTES = 64 * 1024
_MAX_COMMAND_LEN = 2000
_DEFAULT_APPROVAL_TTL = 3600  # 1 ghanta; purani approval zinda nahi rehti
_TIERS = {"T0", "T1", "T2", "T3", "T4", "T5"}

_ROOT = Path(__file__).resolve().parent.parent  # ~/workspace/sarix
_DEFAULT_HTML = _ROOT / "ui" / "companion.html"
_DEFAULT_SANDBOX = _ROOT / "sandbox"
_DEFAULT_TOKEN_FILE = Path.home() / ".sarix" / "companion-token"


class CompanionError(ValueError):
    """Config / validation galti. Message me token kabhi nahi hota."""

    status = 400


class CompanionAuditError(CompanionError):
    """Audit likh nahi paya — fail-closed action ruka (HTTP 500)."""

    status = 500


class ApprovalNotFound(LookupError):
    """Approval id maujood nahi hai."""


class ApprovalConflict(RuntimeError):
    """Approval pending nahi hai (faisla ho chuka / expire)."""


# --------------------------------------------------------------------------
# Token
# --------------------------------------------------------------------------

def _validate_token(token: str, source: str) -> str:
    token = token.strip()
    if len(token) < _MIN_TOKEN_LEN:
        raise CompanionError(
            f"companion token ({source}) bahut chhota hai "
            f"(kam se kam {_MIN_TOKEN_LEN} character); server start nahi hoga"
        )
    if len(token) > _MAX_TOKEN_LEN or any(ch.isspace() for ch in token):
        raise CompanionError(f"companion token ({source}) ka format galat hai")
    return token


def _read_token_file(path: Path) -> str:
    try:
        mode = path.stat().st_mode
    except OSError as exc:
        raise CompanionError(f"token file padhi nahi gayi: {path} ({exc.strerror or exc})") from exc
    if os.name == "posix" and mode & 0o077:
        raise CompanionError(
            f"token file {path} dusro ke liye khuli hai (permission {oct(mode & 0o777)}); "
            "chmod 600 karo, tabhi server chalega"
        )
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CompanionError(f"token file padhi nahi gayi: {path} ({exc.strerror or exc})") from exc
    return _validate_token(raw, f"file {path}")


def load_token(token: str | None = None, token_file: str | os.PathLike | None = None,
               environ: dict | None = None) -> str:
    """Token lao: explicit > env > token file > env-file > default file.

    Token na mile to CompanionError — khula (bina token) server kabhi nahi.
    Return value ko caller print/log na kare; yeh function bhi nahi karta.
    """
    env = os.environ if environ is None else environ
    if token:
        return _validate_token(token, "explicit")
    env_token = env.get(TOKEN_ENV)
    if env_token:
        return _validate_token(env_token, f"env {TOKEN_ENV}")
    if token_file:
        return _read_token_file(Path(token_file).expanduser())
    env_file = env.get(TOKEN_FILE_ENV)
    if env_file:
        return _read_token_file(Path(env_file).expanduser())
    if _DEFAULT_TOKEN_FILE.exists():
        return _read_token_file(_DEFAULT_TOKEN_FILE)
    raise CompanionError(
        "companion token nahi mila. "
        f"Env {TOKEN_ENV} set karo, ya token file banao: "
        "python3 -m sarix.companion --init-token-file ~/.sarix/companion-token "
        "(token print nahi hoga, file me rahega). Bina token server nahi chalega."
    )


def generate_token_file(path: str | os.PathLike) -> Path:
    """Naya random token file me likho (0600). Token return/print nahi hota.

    Maujooda file overwrite nahi hoti — purana token chup-chaap badalna
    paired phone ko bina bataye tod dega; pehle khud hatao, phir banao.
    """
    target = Path(path).expanduser()
    parent = target.parent
    created_parent = not parent.exists()
    parent.mkdir(parents=True, exist_ok=True)
    if created_parent and os.name == "posix":
        os.chmod(parent, 0o700)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, (secrets.token_urlsafe(32) + "\n").encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    return target


def is_loopback_host(host: str) -> bool:
    """True sirf localhost / loopback IP ke liye. 0.0.0.0 loopback nahi hai."""
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# --------------------------------------------------------------------------
# Approval queue
# --------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


class ApprovalQueue:
    """In-memory pending approvals. Faisla sirf pending par, ek hi baar.

    Queue process ke andar rehti hai: server restart par pending items
    gayab (faisla hue bina) — yeh jaan-bujh kar hai, purani approval
    restart ke baad zinda karke execute karna khatarnak hota. Core ko
    restart ke baad approval dobara maangni hogi.
    """

    def __init__(self, max_items: int = 200) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, dict] = {}
        self._max_items = max_items

    def _expire_locked(self, moment: datetime) -> list[dict]:
        expired = []
        for item in self._items.values():
            if item["status"] == "pending" and item["_expires_at"] is not None \
                    and moment >= item["_expires_at"]:
                item["status"] = "expired"
                expired.append(self._public(item))
        return expired

    @staticmethod
    def _public(item: dict) -> dict:
        return {key: value for key, value in item.items() if not key.startswith("_")}

    def add(self, title: str, description: str = "", action: dict | None = None,
            tier: str | None = None, ttl_seconds: float | None = _DEFAULT_APPROVAL_TTL,
            source: str = "core") -> tuple[dict, list[dict]]:
        """Naya pending item. (item, is dauraan expire hue items) wapas."""
        title = (title or "").strip()
        if not title:
            raise CompanionError("approval title khaali hai")
        if len(title) > 300:
            raise CompanionError("approval title bahut lamba hai (max 300)")
        description = (description or "").strip()
        if len(description) > 2000:
            raise CompanionError("approval description bahut lamba hai (max 2000)")
        if action is not None and not isinstance(action, dict):
            raise CompanionError("approval action dict hona chahiye")
        if tier is not None and tier not in _TIERS:
            raise CompanionError(f"approval tier galat hai: {tier!r} (T0..T5)")
        if ttl_seconds is not None and not (10 <= float(ttl_seconds) <= 86400):
            raise CompanionError("ttl_seconds 10..86400 ke beech hona chahiye")

        moment = _now()
        with self._lock:
            expired = self._expire_locked(moment)
            if len(self._items) >= self._max_items:
                # Faisla hue purane items hatao; pending kabhi chup-chaap nahi.
                for old_id in [i for i, it in self._items.items()
                               if it["status"] != "pending"]:
                    del self._items[old_id]
                    if len(self._items) < self._max_items:
                        break
            if len(self._items) >= self._max_items:
                raise CompanionError("approval queue bhari hai; pehle pending faisle karo")
            item = {
                "id": secrets.token_hex(8),
                "title": title,
                "description": description,
                "action": action,
                "tier": tier,
                "status": "pending",
                "source": source,
                "created_at": _iso(moment),
                "expires_at": _iso(moment + timedelta(seconds=float(ttl_seconds)))
                if ttl_seconds is not None else None,
                "decided_at": None,
                "_expires_at": moment + timedelta(seconds=float(ttl_seconds))
                if ttl_seconds is not None else None,
            }
            self._items[item["id"]] = item
            return self._public(item), expired

    def list(self, status: str | None = None) -> tuple[list[dict], list[dict]]:
        with self._lock:
            expired = self._expire_locked(_now())
            items = [self._public(it) for it in self._items.values()
                     if status is None or it["status"] == status]
            items.sort(key=lambda it: it["created_at"])
            return items, expired

    def get(self, approval_id: str) -> tuple[dict, list[dict]]:
        with self._lock:
            expired = self._expire_locked(_now())
            item = self._items.get(approval_id)
            if item is None:
                raise ApprovalNotFound(approval_id)
            return self._public(item), expired

    def discard(self, approval_id: str) -> None:
        """Item poori tarah hatao (audit-fail rollback ke liye)."""
        with self._lock:
            self._items.pop(approval_id, None)

    def pending_count(self) -> int:
        with self._lock:
            self._expire_locked(_now())
            return sum(1 for it in self._items.values() if it["status"] == "pending")

    def decide(self, approval_id: str, approved: bool, before_commit=None) -> dict:
        """Pending item par faisla. before_commit(item) lock ke andar,
        mutation se pehle chalta hai (audit ke liye): woh fail ho to
        item pending hi rehta hai — aadha faisla kabhi nahi."""
        with self._lock:
            self._expire_locked(_now())
            item = self._items.get(approval_id)
            if item is None:
                raise ApprovalNotFound(approval_id)
            if item["status"] != "pending":
                raise ApprovalConflict(
                    f"approval {approval_id} pending nahi hai (status: {item['status']})")
            decided = self._public(item)
            decided["status"] = "approved" if approved else "rejected"
            decided["decided_at"] = _iso(_now())
            if before_commit is not None:
                before_commit(decided)
            item["status"] = decided["status"]
            item["decided_at"] = decided["decided_at"]
            return decided


# --------------------------------------------------------------------------
# App logic (HTTP se alag, taaki core bhi seedha use kar sake)
# --------------------------------------------------------------------------

class CompanionApp:
    """Companion ka dimaag: token, approvals, kill switch, audit, intent.

    Paths default core ke convention se milte hain (sarix/core.py):
    killswitch ``<sandbox>.sarix-killswitch`` (env SARIX_KILLSWITCH),
    audit ``<sandbox>.sarix-audit.log`` (env SARIX_AUDIT_LOG), taaki
    companion ka trip core ko sach me roke aur audit ek hi chain me jaye.
    """

    def __init__(self, token: str | None = None,
                 token_file: str | os.PathLike | None = None,
                 environ: dict | None = None,
                 sandbox_dir: str | os.PathLike | None = None,
                 killswitch_path: str | os.PathLike | None = None,
                 audit_path: str | os.PathLike | None = None,
                 html_path: str | os.PathLike | None = None,
                 on_decision=None,
                 max_auth_failures: int = 20,
                 auth_window_seconds: float = 60.0) -> None:
        env = os.environ if environ is None else environ
        self._token = load_token(token=token, token_file=token_file, environ=env)
        self.sandbox_dir = Path(sandbox_dir).expanduser() if sandbox_dir else _DEFAULT_SANDBOX
        base = self.sandbox_dir.resolve()
        if killswitch_path:
            self.killswitch_path = Path(killswitch_path).expanduser()
            self._extra_kill_paths: list[Path] = []
        else:
            self.killswitch_path = Path(
                env.get("SARIX_KILLSWITCH") or str(base) + ".sarix-killswitch")
            # ui_server sandbox ke andar trip karta hai; core use bhi dekhta
            # hai, to companion ka status/reset bhi dekhe — warna "reset ho
            # gaya" ke baad bhi core ruka rahega aur status jhooth bolega.
            self._extra_kill_paths = [
                self.sandbox_dir / ".sarix-killswitch",
                self.sandbox_dir / ".sarix_killswitch",
                self.sandbox_dir / "KILLSWITCH",
            ]
        self.audit_path = Path(
            audit_path).expanduser() if audit_path else Path(
            env.get("SARIX_AUDIT_LOG") or str(base) + ".sarix-audit.log")
        self.html_path = Path(html_path).expanduser() if html_path else _DEFAULT_HTML
        self.on_decision = on_decision
        self.approvals = ApprovalQueue()
        self.started_at = _iso(_now())
        self._max_auth_failures = max_auth_failures
        self._auth_window = auth_window_seconds
        self._auth_lock = threading.Lock()
        self._auth_fails: dict[str, dict] = {}

    # -- token / auth ------------------------------------------------------

    def check_token(self, provided: str | None) -> bool:
        if not provided:
            return False
        return hmac.compare_digest(provided.strip(), self._token)

    def auth_rate_limited(self, client_ip: str) -> float:
        """Rate-limit bacha hua samay (seconds), warna 0."""
        now = time.monotonic()
        with self._auth_lock:
            entry = self._auth_fails.get(client_ip)
            if entry and entry["limited_until"] > now:
                return entry["limited_until"] - now
            return 0.0

    def note_auth_failure(self, client_ip: str) -> str | None:
        """Galat token ginno. "first" pehli failure par, "limited" jab
        rate-limit lage, warna None — taaki audit sirf in do par likhe
        aur attacker audit log flood na kar sake."""
        now = time.monotonic()
        with self._auth_lock:
            entry = self._auth_fails.setdefault(
                client_ip, {"fails": [], "limited_until": 0.0, "limit_audited": False})
            entry["fails"] = [t for t in entry["fails"] if now - t < self._auth_window]
            entry["fails"].append(now)
            if len(entry["fails"]) >= self._max_auth_failures \
                    and entry["limited_until"] <= now:
                entry["limited_until"] = now + self._auth_window
                entry["fails"] = []
                if not entry["limit_audited"]:
                    entry["limit_audited"] = True
                    return "limited"
                return None
            if len(entry["fails"]) == 1:
                return "first"
            return None

    def note_auth_success(self, client_ip: str) -> None:
        with self._auth_lock:
            self._auth_fails.pop(client_ip, None)

    # -- audit -------------------------------------------------------------

    def _audit(self, event: dict, required: bool) -> bool:
        """Audit entry. required=True par fail = CompanionError (fail-closed)."""
        if _audit_mod is None:
            if required:
                raise CompanionAuditError(
                    "audit module available nahi hai — action roka gaya (fail-closed)")
            return False
        try:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            _audit_mod.AuditLog(str(self.audit_path)).append(
                {"source": "companion", **event})
            return True
        except Exception as exc:
            if required:
                raise CompanionAuditError(
                    f"audit log me likh nahi paya ({type(exc).__name__}) — "
                    "action roka gaya (fail-closed)") from exc
            return False

    def _audit_expired(self, expired: list[dict]) -> None:
        for item in expired:
            self._audit({"event": "companion_approval_expired",
                         "approval_id": item["id"]}, required=False)

    # -- kill switch ---------------------------------------------------------

    def kill_tripped(self) -> bool:
        if _killswitch_mod is not None:
            try:
                if _killswitch_mod.KillSwitch(str(self.killswitch_path)).tripped():
                    return True
            except Exception:
                if self.killswitch_path.exists():
                    return True
        elif self.killswitch_path.exists():
            return True
        return any(path.exists() for path in self._extra_kill_paths)

    def trip_kill_switch(self, reason: str = "", via: str = "companion") -> dict:
        """Trip hamesha hota hai; audit fail ho to bhi. audit_ok sach batata hai."""
        reason = (reason or "").strip()[:300]
        if _killswitch_mod is not None:
            _killswitch_mod.KillSwitch(str(self.killswitch_path)).trip(
                reason or f"companion se trip ({via})")
        else:  # module gayab: file hi signal hai, khud banao
            self.killswitch_path.parent.mkdir(parents=True, exist_ok=True)
            self.killswitch_path.write_text(
                json.dumps({"tripped": True, "ts": _iso(_now()),
                            "reason": reason or f"companion se trip ({via})"}) + "\n",
                encoding="utf-8")
        audit_ok = self._audit(
            {"event": "companion_killswitch_trip", "via": via, "reason": reason},
            required=False)
        return {"ok": True, "killswitch_tripped": True, "audit_ok": audit_ok}

    def reset_kill_switch(self, via: str = "companion") -> dict:
        """Reset fail-closed: audit likh paye tabhi switch khulega."""
        self._audit({"event": "companion_killswitch_reset", "via": via}, required=True)
        if _killswitch_mod is not None:
            _killswitch_mod.KillSwitch(str(self.killswitch_path)).reset()
        else:
            self.killswitch_path.unlink(missing_ok=True)
        for path in self._extra_kill_paths:
            path.unlink(missing_ok=True)
        return {"ok": True, "killswitch_tripped": self.kill_tripped(), "audit_ok": True}

    # -- approvals -----------------------------------------------------------

    def create_approval(self, payload: dict, source: str = "api") -> dict:
        if not isinstance(payload, dict):
            raise CompanionError("approval payload dict hona chahiye")
        ttl = payload.get("ttl_seconds", _DEFAULT_APPROVAL_TTL)
        if ttl is None and source == "api":
            ttl = _DEFAULT_APPROVAL_TTL  # API se bina-expiry approval nahi
        item, expired = self.approvals.add(
            title=str(payload.get("title") or ""),
            description=str(payload.get("description") or ""),
            action=payload.get("action"),
            tier=payload.get("tier"),
            ttl_seconds=ttl,
            source=source,
        )
        self._audit_expired(expired)
        try:
            self._audit(
                {"event": "companion_approval_created", "approval_id": item["id"],
                 "title": item["title"][:200],
                 "action_kind": (item["action"] or {}).get("kind"),
                 "tier": item["tier"], "via": source},
                required=True)
        except CompanionAuditError:
            # Audit bina approval zinda nahi rahegi: item hi hata do.
            self.approvals.discard(item["id"])
            raise
        return item

    def add_approval(self, title: str, description: str = "",
                     action: dict | None = None, tier: str | None = None,
                     ttl_seconds: float | None = _DEFAULT_APPROVAL_TTL) -> dict:
        """Core ke liye seedha raasta (bina HTTP): approval maango."""
        return self.create_approval(
            {"title": title, "description": description, "action": action,
             "tier": tier, "ttl_seconds": ttl_seconds}, source="core")

    def list_approvals(self, status: str | None = None) -> list[dict]:
        items, expired = self.approvals.list(status=status)
        self._audit_expired(expired)
        return items

    def get_approval(self, approval_id: str) -> dict:
        item, expired = self.approvals.get(approval_id)
        self._audit_expired(expired)
        return item

    def decide_approval(self, approval_id: str, approved: bool,
                        via: str = "companion") -> dict:
        """Faisla sirf pending par; audit pehle (lock ke andar), phir mutation.

        Faisla record hota hai, action yahan execute nahi hota — core
        on_decision callback ya GET /api/approvals/<id> poll karke, policy
        dobara check karke, khud execute karega.
        """
        def audit_first(decided: dict) -> None:
            self._audit(
                {"event": "companion_approval_decided",
                 "approval_id": decided["id"],
                 "decision": decided["status"],
                 "title": decided["title"][:200],
                 "action_kind": (decided["action"] or {}).get("kind"),
                 "tier": decided["tier"], "via": via},
                required=True)

        try:
            item = self.approvals.decide(approval_id, approved,
                                         before_commit=audit_first)
        except ApprovalConflict:
            self._audit({"event": "companion_approval_decide_rejected",
                         "approval_id": approval_id,
                         "decision": "approved" if approved else "rejected",
                         "reason": "not_pending", "via": via}, required=False)
            raise
        callback_ok = None
        if self.on_decision is not None:
            try:
                self.on_decision(item)
                callback_ok = True
            except Exception:
                callback_ok = False
                self._audit({"event": "companion_decision_callback_failed",
                             "approval_id": item["id"]}, required=False)
        return {**item, "executed": False, "callback_ok": callback_ok,
                "note": "Faisla record ho gaya. Execution core karega, "
                        "companion khud action nahi chalata."}

    # -- voice-text command ----------------------------------------------------

    def command(self, text: str, via: str = "companion") -> dict:
        """Hinglish command ka intent result. Execution yahan nahi hota;
        sirf stop intent kill switch trip karta hai."""
        text = (text or "").strip()
        if not text:
            raise CompanionError("command khaali hai")
        if len(text) > _MAX_COMMAND_LEN:
            raise CompanionError(f"command bahut lamba hai (max {_MAX_COMMAND_LEN})")
        if _intent_mod is not None:
            intent = _intent_mod.parse(text)
        else:  # pragma: no cover - module gayab ho to jhootha intent nahi
            intent = {"intent": "unknown", "slots": {}, "confidence": 0.0,
                      "raw": text}
        tripped_before = self.kill_tripped()
        audit_ok = self._audit(
            {"event": "companion_command", "intent": intent.get("intent"),
             "confidence": intent.get("confidence"), "text_len": len(text),
             "via": via},
            required=False)
        if intent.get("intent") == "stop":
            result = self.trip_kill_switch(reason="voice-text stop command", via=via)
            return {"ok": True, "intent": intent, "executed": False,
                    "killswitch_tripped": True,
                    "audit_ok": audit_ok and result["audit_ok"],
                    "note": "Stop samjha — kill switch trip ho gaya."}
        if tripped_before:
            return {"ok": False, "intent": intent, "executed": False,
                    "killswitch_tripped": True, "audit_ok": audit_ok,
                    "error": "kill switch tripped hai — pehle reset karo, "
                             "tab command chalega",
                    "note": "Intent samjha, lekin kill switch tripped hai."}
        return {"ok": True, "intent": intent, "executed": False,
                "killswitch_tripped": False, "audit_ok": audit_ok,
                "note": "Intent samjha. Companion execute nahi karta — "
                        "asli kaam core karega."}

    # -- status ----------------------------------------------------------------

    def status(self, lan_exposed: bool = False) -> dict:
        audit_info: dict = {"available": _audit_mod is not None}
        if _audit_mod is not None:
            try:
                audit_info.update(_audit_mod.AuditLog(str(self.audit_path)).verify())
            except Exception as exc:  # verify fail = sach batao, chhupao nahi
                audit_info.update({"ok": False, "error": type(exc).__name__})
        return {
            "ok": True,
            "app": APP_NAME,
            "companion": True,
            "started_at": self.started_at,
            "server_time": _iso(_now()),
            "killswitch_tripped": self.kill_tripped(),
            "pending_approvals": self.approvals.pending_count(),
            "audit": audit_info,
            "lan_exposed": lan_exposed,
            "warning": ("LAN par khula hai (plain HTTP) — sirf apne bharose "
                        "wale network par rakho, internet par kabhi nahi."
                        if lan_exposed else
                        "Sirf localhost par hai — phone se kholne ke liye "
                        "--allow-lan chahiye (docs dekho)."),
        }


# --------------------------------------------------------------------------
# HTTP layer
# --------------------------------------------------------------------------

_APPROVAL_RE = re.compile(r"^/api/approvals/([A-Za-z0-9_-]+)(?:/(approve|reject))?$")
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


class _Handler(BaseHTTPRequestHandler):
    server_version = "SarixCompanion/0.1"
    sys_version = ""  # Python version banner me mat batao

    # -- helpers -----------------------------------------------------------

    @property
    def _app(self) -> CompanionApp:
        return self.server.companion_app  # type: ignore[attr-defined]

    @property
    def _lan_exposed(self) -> bool:
        return self.server.companion_lan_exposed  # type: ignore[attr-defined]

    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        pass  # log me kuch nahi: token/header kabhi print nahi hoga

    def _send(self, status: int, body: bytes, content_type: str,
              extra_headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; connect-src 'self'; "
            "img-src 'self' data:; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'")
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload: dict,
                   extra_headers: dict | None = None) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", extra_headers)

    def _read_json_body(self) -> tuple[dict | None, tuple[int, dict] | None]:
        """(data, error) — error ho to (status, payload)."""
        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length) if raw_length is not None else 0
        except ValueError:
            return None, (400, {"ok": False, "error": "Content-Length galat hai"})
        if length < 0:
            return None, (400, {"ok": False, "error": "Content-Length galat hai"})
        if length > _MAX_BODY_BYTES:
            return None, (413, {"ok": False,
                                "error": f"body bahut badi hai (max {_MAX_BODY_BYTES} bytes)"})
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw:
            return {}, None
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type != "application/json":
            return None, (415, {"ok": False,
                                "error": "Content-Type application/json chahiye"})
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None, (400, {"ok": False, "error": "JSON body galat hai"})
        if not isinstance(data, dict):
            return None, (400, {"ok": False, "error": "JSON object chahiye"})
        return data, None

    def _host_allowed(self) -> bool:
        """Loopback bind par DNS-rebinding rok: Host sirf loopback naam/IP."""
        if self._lan_exposed:
            return True  # LAN me phone IP/mDNS se aata hai; token + no-CORS raksha hai
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):  # [::1]:8766
            host = host[1:].split("]", 1)[0]
        else:
            host = host.split(":", 1)[0]
        return host in _LOOPBACK_HOSTS

    def _authorized(self) -> bool:
        """Token check + rate-limit + audit. False par jawab bhej diya gaya hai."""
        app = self._app
        client_ip = self.client_address[0] if self.client_address else "?"
        remaining = app.auth_rate_limited(client_ip)
        if remaining > 0:
            self._send_json(429, {"ok": False,
                                  "error": "bahut galat token koshish — thodi der ruko"},
                            {"Retry-After": str(int(remaining) + 1)})
            return False
        provided = None
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            provided = auth[7:]
        if not provided:
            provided = self.headers.get("X-Sarix-Token")
        if app.check_token(provided):
            app.note_auth_success(client_ip)
            return True
        failure_kind = app.note_auth_failure(client_ip)
        if failure_kind == "first":
            app._audit({"event": "companion_auth_failure", "client_ip": client_ip,
                        "path": urlsplit(self.path).path}, required=False)
        elif failure_kind == "limited":
            app._audit({"event": "companion_auth_rate_limited",
                        "client_ip": client_ip}, required=False)
        self._send_json(401, {"ok": False,
                              "error": "token chahiye ya galat hai — "
                                       "Authorization: Bearer <token> bhejo"},
                        {"WWW-Authenticate": 'Bearer realm="Sarix companion"'})
        return False

    # -- routing -------------------------------------------------------------

    def _handle(self) -> None:
        if not self._host_allowed():
            self._send_json(403, {"ok": False, "error": "Host allowed nahi hai"})
            return
        path = urlsplit(self.path).path
        method = self.command

        # Static shell: koi data/secret nahi, token yahin type hota hai.
        if path in ("/", "/index.html", "/companion.html"):
            if method not in ("GET", "HEAD"):
                self._send_json(405, {"ok": False, "error": "method allowed nahi hai"})
                return
            try:
                body = self._app.html_path.read_bytes()
            except OSError:
                self._send_json(500, {"ok": False,
                                      "error": "companion.html nahi mili — "
                                               "ui/companion.html check karo"})
                return
            self._send(200, body, "text/html; charset=utf-8")
            return

        if not path.startswith("/api/"):
            self._send_json(404, {"ok": False, "error": f"route nahi hai: {path}"})
            return

        # Har API route token ke peeche hai — unknown route bhi pehle 401,
        # taaki bina token kuch pata na chale.
        if not self._authorized():
            return

        try:
            self._route_api(method, path)
        except CompanionError as exc:
            self._send_json(exc.status, {"ok": False, "error": str(exc)})
        except ApprovalNotFound:
            self._send_json(404, {"ok": False, "error": "approval nahi mili"})
        except ApprovalConflict as exc:
            self._send_json(409, {"ok": False, "error": str(exc)})
        except BrokenPipeError:  # phone ne beech me band kar diya
            pass
        except Exception as exc:  # sachha 500, jhootha ok kabhi nahi
            self._send_json(500, {"ok": False,
                                  "error": f"companion fail hua ({type(exc).__name__})"})

    def _route_api(self, method: str, path: str) -> None:
        app = self._app

        if path == "/api/health":
            if method != "GET":
                return self._method_not_allowed()
            return self._send_json(200, {"ok": True, "app": APP_NAME, "companion": True})

        if path == "/api/status":
            if method != "GET":
                return self._method_not_allowed()
            return self._send_json(200, app.status(lan_exposed=self._lan_exposed))

        if path == "/api/approvals":
            if method == "GET":
                return self._send_json(200, {"ok": True,
                                             "approvals": app.list_approvals()})
            if method == "POST":
                data, error = self._read_json_body()
                if error:
                    return self._send_json(*error)
                item = app.create_approval(data, source="api")
                return self._send_json(201, {"ok": True, "approval": item})
            return self._method_not_allowed()

        match = _APPROVAL_RE.match(path)
        if match:
            approval_id, action = match.group(1), match.group(2)
            if action is None:
                if method != "GET":
                    return self._method_not_allowed()
                return self._send_json(200, {"ok": True,
                                             "approval": app.get_approval(approval_id)})
            if method != "POST":
                return self._method_not_allowed()
            _data, error = self._read_json_body()
            if error:
                return self._send_json(*error)
            item = app.decide_approval(approval_id, approved=(action == "approve"))
            return self._send_json(200, {"ok": True, "approval": item})

        if path == "/api/killswitch/trip":
            if method != "POST":
                return self._method_not_allowed()
            data, error = self._read_json_body()
            if error:
                return self._send_json(*error)
            result = app.trip_kill_switch(reason=str(data.get("reason") or ""))
            return self._send_json(200, result)

        if path == "/api/killswitch/reset":
            if method != "POST":
                return self._method_not_allowed()
            data, error = self._read_json_body()
            if error:
                return self._send_json(*error)
            if data.get("confirm") is not True:
                return self._send_json(400, {
                    "ok": False,
                    "error": "reset ke liye {\"confirm\": true} chahiye — "
                             "galti se switch na khule"})
            return self._send_json(200, app.reset_kill_switch())

        if path == "/api/command":
            if method != "POST":
                return self._method_not_allowed()
            data, error = self._read_json_body()
            if error:
                return self._send_json(*error)
            result = app.command(str(data.get("text") or ""))
            return self._send_json(200, result)

        self._send_json(404, {"ok": False, "error": f"route nahi hai: {path}"})

    def _method_not_allowed(self) -> None:
        self._send_json(405, {"ok": False, "error": "method allowed nahi hai"})

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_DELETE = _handle
    do_PATCH = _handle
    do_HEAD = _handle
    do_OPTIONS = _handle


class CompanionServer:
    """Threading HTTP server + CompanionApp. Test port=0 (ephemeral) use kare."""

    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                 allow_lan: bool = False, app: CompanionApp | None = None,
                 **app_kwargs) -> None:
        self.host = host
        self.lan_exposed = not is_loopback_host(host)
        if self.lan_exposed and not allow_lan:
            raise CompanionError(
                f"host {host} localhost nahi hai — LAN par kholna hai to "
                "allow_lan=True / --allow-lan explicit do. Warning: plain "
                "HTTP LAN par padha ja sakta hai; sirf bharose wala network, "
                "kabhi internet/port-forward nahi.")
        self.app = app if app is not None else CompanionApp(**app_kwargs)
        self._httpd = ThreadingHTTPServer((host, port), _Handler)
        self._httpd.daemon_threads = True
        self._httpd.companion_app = self.app  # type: ignore[attr-defined]
        self._httpd.companion_lan_exposed = self.lan_exposed  # type: ignore[attr-defined]
        self._thread: threading.Thread | None = None

    @property
    def address(self) -> tuple[str, int]:
        return self._httpd.server_address[:2]

    @property
    def port(self) -> int:
        return self._httpd.server_address[1]

    def add_approval(self, *args, **kwargs) -> dict:
        """Core ke liye: phone par approval card bhejo (in-process)."""
        return self.app.add_approval(*args, **kwargs)

    def start(self) -> "CompanionServer":
        """Background thread me chalao (test / core ke saath)."""
        if self._thread is None:
            self._thread = threading.Thread(
                target=lambda: self._httpd.serve_forever(poll_interval=0.05),
                name="sarix-companion",
                daemon=True)
            self._thread.start()
        return self

    def serve_forever(self) -> None:
        self._httpd.serve_forever()

    def shutdown(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> "CompanionServer":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.shutdown()


def make_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                allow_lan: bool = False, **app_kwargs) -> CompanionServer:
    """Server banao bina chalaye (ui_server.make_server jaisa pattern)."""
    return CompanionServer(host=host, port=port, allow_lan=allow_lan, **app_kwargs)


def serve(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
          allow_lan: bool = False, **app_kwargs) -> None:
    """Blocking chalao. Token kabhi print nahi hota — sirf URL + warning."""
    server = make_server(host=host, port=port, allow_lan=allow_lan, **app_kwargs)
    actual_host, actual_port = server.address
    if server.lan_exposed:
        print("=" * 64)
        print("WARNING: Sarix companion LAN par khula hai (plain HTTP).")
        print("Token aur approval traffic isi Wi-Fi par padha ja sakta hai.")
        print("Sirf apne bharose wale ghar ke network par rakho.")
        print("Public Wi-Fi, port-forward, internet par KABHI nahi.")
        print("=" * 64)
        print(f"Phone browser me kholo: http://<is-computer-ka-LAN-IP>:{actual_port}/")
        print("Token wahan type karo (token file/env me hai, yahan print nahi hoga).")
    else:
        print(f"Sarix companion: http://{actual_host}:{actual_port}/ (sirf localhost)")
        print("Phone se kholna hai to --host 0.0.0.0 --allow-lan (warning padho).")
    print("Ctrl+C band karne ke liye.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sarix.companion",
        description="Sarix phone companion (local web, token-protected). "
                    "Token env SARIX_COMPANION_TOKEN ya token file se aata hai; "
                    "kabhi print nahi hota.")
    parser.add_argument("--host", default=DEFAULT_HOST,
                        help="bind host (default 127.0.0.1, sirf localhost)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help=f"port (default {DEFAULT_PORT})")
    parser.add_argument("--allow-lan", action="store_true",
                        help="LAN par kholne ki explicit ijazat (plain HTTP warning ke saath)")
    parser.add_argument("--sandbox", default=None,
                        help="sandbox dir (killswitch/audit path isse bante hain)")
    parser.add_argument("--token-file", default=None,
                        help="token file path (chmod 600 hona chahiye)")
    parser.add_argument("--init-token-file", default=None, metavar="PATH",
                        help="naya random token file me banao (print nahi hoga) aur ruk jao")
    args = parser.parse_args(argv)

    if args.init_token_file:
        try:
            target = generate_token_file(args.init_token_file)
        except FileExistsError:
            print(f"Token file pehle se hai: {args.init_token_file} — "
                  "overwrite nahi kiya. Naya chahiye to pehle khud hatao.",
                  file=sys.stderr)
            return 2
        except OSError as exc:
            print(f"Token file ban nahi payi: {exc}", file=sys.stderr)
            return 2
        print(f"Token file ban gayi: {target} (permission 600).")
        print("Token print nahi kiya gaya — phone par type karne ke liye "
              "file khud kholkar dekho, kisi ko bhejo mat, commit mat karo.")
        return 0

    try:
        serve(host=args.host, port=args.port, allow_lan=args.allow_lan,
              sandbox_dir=args.sandbox, token_file=args.token_file)
    except CompanionError as exc:
        print(f"Sarix companion start nahi hua: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"Sarix companion start nahi hua: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
