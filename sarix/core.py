"""Sarix core engine — planner / executor / verifier loop.

Sach note (quantum-inspired scoring): yahan koi quantum hardware ya
quantum algorithm nahi hai. "Quantum-inspired" ka matlab sirf itna hai
ki classical Python me kai candidate plan ek saath (superposition ki
tarah) bana kar score kiye jaate hain, phir best plan "collapse" karke
chuna jaata hai. Yeh ek classical heuristic hai, quantum computing nahi.

Design:
- Intent: sarix.intent.parse agar mile, warna apna chhota fallback parser.
  Intent module "unknown" de aur fallback ko kuch samajh aaye to fallback
  use hota hai (dusra mauka), warna sachha fail.
- Policy: har action se pehle sarix.policy.PolicyEngine.decide, warna
  fallback tiers. Safety floor hamesha core me hai: mail_send / file_delete
  / pay par approval kabhi skip nahi hota, secret path hamesha blocked.
- Kill switch: har step se pehle check (sarix.killswitch guard + file).
- Audit: sarix.audit.AuditLog guard se append; dry-run me audit bhi nahi
  likhta (dry-run matlab kuch bhi na badle).
- Execution: file ops sarix.linux_op.LinuxOperator ko, web ops
  sarix.browser_op ko dispatch (import guard); module na mile ya crash
  kare to core ka apna sandbox-limited fallback chalta hai.
- mail_draft sirf draft file banata hai, kabhi bhejta nahi. mail_send
  alag action hai aur approval ke bina kabhi execute nahi hota; approval
  milne par bhi, jab tak asli mail transport configured nahi hai, step
  sachha fail hota hai (jhootha "sent" kabhi nahi).

State files sandbox ke BAHAR, uske sibling ke roop me rehti hain taaki
sandbox ke andar sirf user ki files rahein:
  <sandbox>.sarix-killswitch   (env SARIX_KILLSWITCH se override)
  <sandbox>.sarix-audit.log    (env SARIX_AUDIT_LOG se override)
"""

from __future__ import annotations

import hashlib
import os
import re
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

# --------------------------------------------------------------------------
# Optional lane modules (import guard — core akela bhi chalna chahiye)
# --------------------------------------------------------------------------
try:  # lane 6
    from sarix import intent as _intent_mod
except Exception:  # pragma: no cover - guard
    _intent_mod = None

try:  # lane 7
    from sarix import policy as _policy_mod
except Exception:  # pragma: no cover - guard
    _policy_mod = None

try:  # lane 7
    from sarix import audit as _audit_mod
except Exception:  # pragma: no cover - guard
    _audit_mod = None

try:  # lane 7
    from sarix import killswitch as _killswitch_mod
except Exception:  # pragma: no cover - guard
    _killswitch_mod = None

try:  # lane 3
    from sarix import linux_op as _linux_mod
except Exception:  # pragma: no cover - guard
    _linux_mod = None

try:  # lane 2
    from sarix import browser_op as _browser_mod
except Exception:  # pragma: no cover - guard
    _browser_mod = None


# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------
READ_ONLY_KINDS = {"file_find", "file_list", "file_read", "web_fetch",
                   "web_extract", "stop", "noop"}
APPROVAL_ALWAYS_KINDS = {"mail_send", "file_delete", "pay"}
RISK_WEIGHT = {
    "stop": 0, "noop": 0, "file_find": 0, "file_list": 0, "file_read": 1,
    "web_fetch": 2, "web_extract": 2, "mail_draft": 5, "file_write": 6,
    "file_rename": 6, "file_delete": 30, "mail_send": 30, "pay": 60,
}
SECRET_MARKERS = (".env", "id_rsa", "id_ed25519", "credentials",
                  "secret", ".pem", ".key", "password", "api_key",
                  "apikey", "token")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_URL_RE = re.compile(r"(?:https?|file)://[^\s\"'<>]+|data:[^\s\"'<>]+")
_FILENAME_RE = re.compile(r"[\w][\w.\-]*\.[A-Za-z0-9]{1,8}\b")


def _action(kind: str, params: dict, description: str) -> dict:
    return {"kind": kind, "params": params, "description": description}


def _step(ok: bool, action: dict, output: str = "", data: dict | None = None,
          error: str | None = None, seconds: float = 0.0) -> dict:
    return {"ok": bool(ok), "action": action, "output": output,
            "data": data or {}, "error": error, "seconds": float(seconds)}


# --------------------------------------------------------------------------
# Fallback intent parser (lane 6 na mile to)
# --------------------------------------------------------------------------
def _fallback_parse(task: str) -> dict:
    raw = task or ""
    text = raw.strip()
    low = text.lower()
    email = _EMAIL_RE.search(text)
    url = _URL_RE.search(text)
    files = _FILENAME_RE.findall(text)
    # email ke hisse filename jaise dikh sakte hain — hata do
    if email:
        files = [f for f in files if f not in email.group(0)]

    def intent(name, slots, conf):
        return {"intent": name, "slots": slots, "confidence": conf, "raw": raw}

    if not text:
        return intent("unknown", {}, 0.0)

    # stop — sabse pehle, safety
    if re.search(r"\b(stop|halt|cancel|ruk|rukho|ruko|band\s+karo|bandh\s+karo)\b", low):
        return intent("stop", {}, 0.95)

    # mail draft (draft shabd ho to bhejna kabhi nahi samjho)
    if ("mail" in low or "email" in low or "draft" in low) and "draft" in low:
        slots = {}
        if email:
            slots["recipient"] = email.group(0)
        m = re.search(r"subject\s*[:\-]\s*(.+?)(?:\bbody\s*[:\-]|$)", text, re.I | re.S)
        if m:
            slots["subject"] = m.group(1).strip()
        m = re.search(r"body\s*[:\-]\s*(.+)$", text, re.I | re.S)
        if m:
            slots["body"] = m.group(1).strip()
        return intent("mail_draft", slots, 0.9)

    # mail send (approval-gated action banega)
    if ("mail" in low or "email" in low) and re.search(r"\b(bhejo|bhej|send)\b", low):
        slots = {}
        if email:
            slots["recipient"] = email.group(0)
        m = re.search(r"subject\s*[:\-]\s*(.+?)(?:\bbody\s*[:\-]|$)", text, re.I | re.S)
        if m:
            slots["subject"] = m.group(1).strip()
        m = re.search(r"body\s*[:\-]\s*(.+)$", text, re.I | re.S)
        if m:
            slots["body"] = m.group(1).strip()
        return intent("mail_send", slots, 0.85)

    # pay
    if re.search(r"\b(pay|payment|paisa\s+bhejo|paise\s+bhejo)\b", low):
        m = re.search(r"(\d+(?:\.\d+)?)", text)
        return intent("pay", {"amount": m.group(1) if m else ""}, 0.8)

    # rename: "naam badlo X se Y" / "rename X to Y" / "X ka naam Y karo"
    if re.search(r"\b(rename|naam\s+badlo|naam\s+badal|name\s+change)\b", low) \
            or ("naam" in low and len(files) >= 2):
        if len(files) >= 2:
            return intent("file_rename",
                          {"old": files[0], "new": files[1]}, 0.9)
        return intent("file_rename", {}, 0.5)

    # web extract
    if url and re.search(r"\b(website|web|data|nikalo|extract|fetch|page|site|scrape)\b", low):
        q = _URL_RE.sub("", text).strip(" :-")
        return intent("web_extract", {"url": url.group(0), "query": q}, 0.9)
    if url:
        return intent("web_extract", {"url": url.group(0), "query": ""}, 0.7)

    # delete
    if re.search(r"\b(delete|hatao|mitao|remove|trash)\b", low) and files:
        return intent("file_delete", {"path": files[0]}, 0.85)

    # write: "X file me Y likho" / "create file X with content Y"
    if re.search(r"\b(likho|write|create|banao)\b", low) and files:
        content = ""
        m = re.search(r"(?:content|likho|write)\s*[:\-]\s*(.+)$", text, re.I | re.S)
        if m:
            content = m.group(1).strip().strip("\"'")
        else:
            m = re.search(r"[\"']([^\"']+)[\"']", text)
            if m:
                content = m.group(1)
        return intent("file_write", {"path": files[0], "content": content}, 0.8)

    # read
    if re.search(r"\b(padho|read|kholo|open|dikhao)\b", low) and files:
        return intent("file_read", {"path": files[0]}, 0.85)

    # list
    if re.search(r"\b(list|files\s+dikhao|saari\s+files|sab\s+files)\b", low):
        return intent("file_list", {"path": "."}, 0.8)

    # find: "report file dhundho" / "find report.txt"
    if re.search(r"\b(dhundho|dhoondho|dhundo|khojo|find|search|kahan\s+hai)\b", low):
        if files:
            query = files[0]
        else:
            words = [w for w in re.findall(r"[\w\-]+", low)
                     if w not in {"file", "dhundho", "dhoondho", "dhundo",
                                  "khojo", "find", "search", "karo", "ko",
                                  "the", "a", "me", "mein", "please"}]
            query = words[0] if words else ""
        return intent("file_find", {"query": query}, 0.85 if query else 0.4)

    return intent("unknown", {}, 0.1)


# --------------------------------------------------------------------------
# Fallback policy (lane 7 na mile to) — tiers CONTRACT ke hisaab se
# --------------------------------------------------------------------------
def _looks_secret(action: dict) -> bool:
    blob = " ".join(str(v) for v in (action.get("params") or {}).values()).lower()
    return any(marker in blob for marker in SECRET_MARKERS)


def _fallback_decide(action: dict) -> dict:
    kind = action.get("kind", "noop")
    if _looks_secret(action):
        return {"allowed": False, "tier": "T5", "needs_approval": False,
                "reason": "Secret/credential path blocked hai (T5)."}
    if kind == "pay":
        return {"allowed": False, "tier": "T4", "needs_approval": True,
                "reason": "Payment kabhi auto nahi — explicit approval chahiye (T4)."}
    if kind == "mail_send":
        return {"allowed": False, "tier": "T2", "needs_approval": True,
                "reason": "Mail bhejne se pehle approval chahiye (T2)."}
    if kind == "file_delete":
        return {"allowed": False, "tier": "T3", "needs_approval": True,
                "reason": "Delete se pehle approval chahiye (T3)."}
    if kind in {"file_write", "file_rename", "mail_draft"}:
        return {"allowed": True, "tier": "T1", "needs_approval": False,
                "reason": "Reversible write, auto allowed (T1)."}
    return {"allowed": True, "tier": "T0", "needs_approval": False,
            "reason": "Read-only, auto allowed (T0)."}


# --------------------------------------------------------------------------
# Core
# --------------------------------------------------------------------------
class SarixCore:
    """Sarix planner/executor/verifier. Dekho module docstring sach ke liye."""

    def __init__(self, sandbox_dir, approve_fn=None, dry_run: bool = False):
        self.sandbox_dir = Path(sandbox_dir).expanduser()
        self.approve_fn = approve_fn
        self.dry_run = bool(dry_run)
        base = self.sandbox_dir.resolve()
        self.killswitch_path = Path(
            os.environ.get("SARIX_KILLSWITCH")
            or str(base) + ".sarix-killswitch")
        self.audit_path = Path(
            os.environ.get("SARIX_AUDIT_LOG")
            or str(base) + ".sarix-audit.log")

    # -- plan scoring ------------------------------------------------------
    @staticmethod
    def score_plan(plan: list[dict]) -> float:
        """Ek plan ka score: chhota + safe + specific plan zyada score.

        Classical heuristic hai (quantum nahi — module docstring dekho).
        """
        score = 100.0
        score -= 10.0 * len(plan)
        for act in plan:
            score -= RISK_WEIGHT.get(act.get("kind", "noop"), 10)
            params = act.get("params") or {}
            # specific params (pattern/url/recipient bhare hue) bonus
            filled = [v for v in params.values()
                      if v not in (None, "", ".", "*")]
            score += min(4.0, 1.0 * len(filled))
        return score

    @staticmethod
    def score_plans(plans: list[list[dict]]) -> list[list[dict]]:
        """Candidate plans ko best-first order me sort karo.

        Quantum-inspired matlab: kai candidate ek saath rakho, score
        karo, best chuno. Asliyat me yeh classical scoring hai.
        """
        return sorted(plans, key=SarixCore.score_plan, reverse=True)

    # -- intent ------------------------------------------------------------
    def parse_intent(self, task: str) -> dict:
        parsed = None
        if _intent_mod is not None:
            try:
                parsed = _intent_mod.parse(task)
            except Exception:
                parsed = None
        fallback = _fallback_parse(task)
        if isinstance(parsed, dict) and parsed.get("intent") not in (None, "unknown"):
            # Safety cross-check: stop aur mail wale task me galat intent
            # khatarnak hai (jaise "mail bhejo dost@example.com" ko
            # web_extract samajh lena). Wahan fallback parser jeetega.
            if fallback["intent"] == "stop" and parsed["intent"] != "stop":
                return fallback
            if fallback["intent"] in {"mail_draft", "mail_send"} \
                    and parsed["intent"] not in {"mail_draft", "mail_send"}:
                return fallback
            parsed.setdefault("slots", {})
            parsed.setdefault("confidence", 0.5)
            parsed.setdefault("raw", task)
            return parsed
        if fallback["intent"] != "unknown":
            return fallback
        if isinstance(parsed, dict) and parsed.get("intent"):
            parsed.setdefault("slots", {})
            parsed.setdefault("confidence", 0.1)
            parsed.setdefault("raw", task)
            return parsed
        return fallback

    # -- planner -----------------------------------------------------------
    @staticmethod
    def _slot(slots: dict, *keys, default=""):
        for key in keys:
            val = slots.get(key)
            if val not in (None, ""):
                return val
        return default

    def plan_candidates(self, intent: dict) -> list[list[dict]]:
        """Intent se kai candidate plan banao (scoring baad me best chunegi)."""
        name = intent.get("intent", "unknown")
        slots = intent.get("slots") or {}
        raw = intent.get("raw", "")
        email_m = _EMAIL_RE.search(raw or "")
        url_m = _URL_RE.search(raw or "")
        files = _FILENAME_RE.findall(raw or "")
        if email_m:
            files = [f for f in files if f not in email_m.group(0)]

        if name == "stop":
            return [[_action("stop", {}, "Ruk jao — kuch execute mat karo")]]

        if name == "file_find":
            query = str(self._slot(slots, "query", "pattern", "name", "file",
                                   "filename", "keyword", "search",
                                   default=files[0] if files else ""))
            if query.lower() in {"file", "files"}:
                query = files[0] if files else ""
            find = _action("file_find",
                           {"pattern": query, "query": query, "name": query},
                           f"Sandbox me '{query}' dhundho")
            glob = _action("file_find",
                           {"pattern": f"*{query}*", "query": query,
                            "name": query},
                           f"Sandbox me '*{query}*' pattern se dhundho")
            listed = _action("file_list", {"path": "."},
                             "Pehle sandbox ki files list karo")
            return [[find], [glob], [listed, find]]

        if name == "file_list":
            path = str(self._slot(slots, "path", "dir", "directory", default="."))
            return [[_action("file_list", {"path": path},
                             "Sandbox ki files list karo")]]

        if name == "file_rename":
            old = str(self._slot(slots, "old", "from", "source", "src",
                                 "old_name", "current",
                                 default=files[0] if files else ""))
            new = str(self._slot(slots, "new", "to", "destination", "dst",
                                 "new_name", "target",
                                 default=files[1] if len(files) > 1 else ""))
            params = {"old": old, "new": new, "src": old, "dst": new,
                      "source": old, "destination": new,
                      "from": old, "to": new}
            rename = _action("file_rename", params,
                             f"'{old}' ka naam badal kar '{new}' karo")
            check = _action("file_find",
                            {"pattern": old, "query": old, "name": old},
                            f"Pehle '{old}' hai ya nahi check karo")
            return [[rename], [check, rename]]

        if name == "file_read":
            path = str(self._slot(slots, "path", "file", "filename", "name",
                                  default=files[0] if files else ""))
            return [[_action("file_read", {"path": path},
                             f"'{path}' padho")]]

        if name == "file_write":
            path = str(self._slot(slots, "path", "file", "filename", "name",
                                  default=files[0] if files else ""))
            content = str(self._slot(slots, "content", "text", "body",
                                     default=""))
            return [[_action("file_write",
                             {"path": path, "content": content},
                             f"'{path}' me likho")]]

        if name == "file_delete":
            path = str(self._slot(slots, "path", "file", "filename", "name",
                                  default=files[0] if files else ""))
            return [[_action("file_delete", {"path": path},
                             f"'{path}' trash me bhejo (approval chahiye)")]]

        if name == "mail_draft":
            recipient = str(self._slot(
                slots, "recipient", "to", "email", "address",
                default=email_m.group(0) if email_m else ""))
            subject = str(self._slot(slots, "subject", "title",
                                     default="(koi subject nahi)"))
            body = str(self._slot(slots, "body", "text", "content",
                                  "message", default=""))
            draft = _action("mail_draft",
                            {"recipient": recipient, "to": recipient,
                             "subject": subject, "body": body},
                            f"{recipient or 'recipient'} ke liye mail draft "
                            "banao (bhejna nahi hai)")
            return [[draft]]

        if name == "mail_send":
            recipient = str(self._slot(
                slots, "recipient", "to", "email", "address",
                default=email_m.group(0) if email_m else ""))
            subject = str(self._slot(slots, "subject", "title",
                                     default="(koi subject nahi)"))
            body = str(self._slot(slots, "body", "text", "content",
                                  "message", default=""))
            return [[_action("mail_send",
                             {"recipient": recipient, "to": recipient,
                              "subject": subject, "body": body},
                             f"{recipient or 'recipient'} ko mail bhejo "
                             "(approval chahiye)")]]

        if name == "pay":
            amount = str(self._slot(slots, "amount", "value", default=""))
            return [[_action("pay", {"amount": amount},
                             f"Payment {amount} (approval hamesha chahiye)")]]

        if name in {"web_extract", "web_fetch"}:
            url = str(self._slot(slots, "url", "link", "website", "site",
                                 default=url_m.group(0) if url_m else ""))
            query = str(self._slot(slots, "query", "question", "topic",
                                   default=""))
            extract = _action("web_extract", {"url": url, "query": query},
                              f"{url} se data nikalo")
            fetch = _action("web_fetch", {"url": url},
                            f"{url} page fetch karo")
            return [[extract], [fetch]] if name == "web_extract" \
                else [[fetch], [extract]]

        return []  # unknown — koi plan nahi, sachha fail

    # -- policy ------------------------------------------------------------
    def decide(self, action: dict) -> dict:
        decision = None
        if _policy_mod is not None:
            try:
                decision = _policy_mod.PolicyEngine().decide(action)
            except Exception:
                decision = None
        if not isinstance(decision, dict) or "allowed" not in decision:
            decision = _fallback_decide(action)
        decision = {
            "allowed": bool(decision.get("allowed")),
            "tier": str(decision.get("tier", "T0")),
            "needs_approval": bool(decision.get("needs_approval")),
            "reason": str(decision.get("reason", "")),
        }
        # Safety floor: policy module kuch bhi kahe, yeh kabhi auto nahi.
        if action.get("kind") in APPROVAL_ALWAYS_KINDS:
            decision["needs_approval"] = True
        if _looks_secret(action):
            decision.update({"allowed": False, "tier": "T5",
                             "needs_approval": False,
                             "reason": "Secret/credential path blocked hai (T5)."})
        return decision

    # -- kill switch -------------------------------------------------------
    def kill_tripped(self) -> bool:
        # Dusre process/lane ne sandbox ke andar trip file rakhi ho to bhi rukna hai.
        for name in (".sarix-killswitch", ".sarix_killswitch", "KILLSWITCH"):
            if (self.sandbox_dir / name).exists():
                return True
        if _killswitch_mod is not None:
            try:
                return bool(_killswitch_mod.KillSwitch(
                    str(self.killswitch_path)).tripped())
            except Exception:
                pass
        return self.killswitch_path.exists()

    def trip_kill_switch(self) -> None:
        if _killswitch_mod is not None:
            try:
                _killswitch_mod.KillSwitch(str(self.killswitch_path)).trip()
                return
            except Exception:
                pass
        self.killswitch_path.parent.mkdir(parents=True, exist_ok=True)
        self.killswitch_path.write_text(
            f"tripped {time.strftime('%Y-%m-%dT%H:%M:%S')}\n", encoding="utf-8")

    def reset_kill_switch(self) -> None:
        if _killswitch_mod is not None:
            try:
                _killswitch_mod.KillSwitch(str(self.killswitch_path)).reset()
            except Exception:
                pass
        for path in (self.killswitch_path,
                     self.sandbox_dir / ".sarix-killswitch",
                     self.sandbox_dir / ".sarix_killswitch",
                     self.sandbox_dir / "KILLSWITCH"):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    # -- audit -------------------------------------------------------------
    def _audit(self, event: dict) -> None:
        if self.dry_run:
            return  # dry-run me kuch bhi nahi badalna, audit file bhi nahi
        event = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **event}
        if _audit_mod is not None:
            try:
                self.audit_path.parent.mkdir(parents=True, exist_ok=True)
                _audit_mod.AuditLog(str(self.audit_path)).append(event)
                return
            except Exception:
                pass
        # Fallback: hash-chain wali JSON-lines file khud likho.
        try:
            import json
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            prev = ""
            if self.audit_path.exists():
                lines = self.audit_path.read_text(
                    encoding="utf-8", errors="ignore").strip().splitlines()
                if lines:
                    try:
                        prev = json.loads(lines[-1]).get("hash", "")
                    except Exception:
                        prev = ""
            payload = json.dumps(event, ensure_ascii=False, sort_keys=True)
            digest = hashlib.sha256((prev + payload).encode()).hexdigest()
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({**event, "prev": prev, "hash": digest},
                                    ensure_ascii=False) + "\n")
        except OSError:
            pass  # audit fail ho to kaam nahi rokna, par jhooth bhi nahi bolna

    # -- sandbox path safety ------------------------------------------------
    def _inside(self, raw_path: str) -> Path | None:
        """Path sandbox ke andar resolve ho to Path, warna None."""
        if raw_path in (None, "", "."):
            return self.sandbox_dir.resolve()
        candidate = Path(str(raw_path)).expanduser()
        if not candidate.is_absolute():
            candidate = self.sandbox_dir / candidate
        resolved = candidate.resolve()
        root = self.sandbox_dir.resolve()
        if resolved == root or root in resolved.parents:
            return resolved
        return None

    def _path_violation(self, action: dict) -> str | None:
        kind = action.get("kind")
        params = action.get("params") or {}
        checks: list[str] = []
        if kind in {"file_read", "file_write", "file_delete", "file_list"}:
            checks.append(str(params.get("path", ".")))
        elif kind == "file_rename":
            checks.append(str(params.get("new", "")))
            old = str(params.get("old", ""))
            if "/" in old or old.startswith(".."):
                checks.append(old)
        elif kind == "file_find":
            pattern = str(params.get("pattern", ""))
            if ".." in pattern:
                return f"Pattern sandbox ke bahar ja raha hai: {pattern}"
        for raw in checks:
            if raw and self._inside(raw) is None:
                return f"Path sandbox ke bahar hai, reject: {raw}"
        return None

    # -- executor dispatch ---------------------------------------------------
    def _execute_action(self, action: dict) -> dict:
        kind = action.get("kind", "noop")
        started = time.perf_counter()
        try:
            if kind in {"stop", "noop"}:
                result = _step(True, action, "Ruk gaya." if kind == "stop"
                               else "Kuch nahi kiya.")
            elif kind == "mail_draft":
                result = self._mail_draft(action)
            elif kind == "mail_send":
                # Approval mil chuka hai tabhi yahan aaye; phir bhi asli
                # transport configured nahi hai — sachha fail, jhootha sent nahi.
                result = _step(
                    False, action, "",
                    {"sent": False,
                     "recipient": (action.get("params") or {}).get("recipient", "")},
                    "Mail transport configured nahi hai, mail bheja NAHI gaya.")
            elif kind == "pay":
                result = _step(
                    False, action, "", {"paid": False},
                    "Payment rail configured nahi hai, payment hua NAHI.")
            elif kind in {"web_fetch", "web_extract"}:
                result = self._web(action)
            elif kind.startswith("file_"):
                result = self._file(action)
            else:
                result = _step(False, action, "", {},
                               f"Unknown action kind: {kind}")
        except Exception as exc:  # executor crash = sachha fail step
            result = _step(False, action, "", {},
                           f"{type(exc).__name__}: {exc}")
        result["seconds"] = time.perf_counter() - started
        result["action"] = action
        return result

    def _file(self, action: dict) -> dict:
        if _linux_mod is not None:
            try:
                operator = _linux_mod.LinuxOperator(str(self.sandbox_dir))
                result = operator.execute(action)
                if isinstance(result, dict) and "ok" in result:
                    return _step(bool(result.get("ok")), action,
                                 str(result.get("output", "")),
                                 result.get("data") or {},
                                 result.get("error"),
                                 float(result.get("seconds") or 0.0))
            except Exception:
                pass  # linux_op crash — apna fallback chalao
        return self._file_fallback(action)

    def _rel(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.sandbox_dir.resolve()))
        except ValueError:
            return str(path)

    def _find_matches(self, pattern: str) -> list[Path]:
        root = self.sandbox_dir
        if not root.exists():
            return []
        pattern = (pattern or "").strip()
        matches: list[Path] = []
        for path in root.rglob("*"):
            if ".trash" in path.parts or not path.is_file():
                continue
            name = path.name
            if not pattern or pattern == "*":
                matches.append(path)
            elif any(ch in pattern for ch in "*?["):
                import fnmatch
                if fnmatch.fnmatch(name.lower(), pattern.lower()):
                    matches.append(path)
            elif pattern.lower() in name.lower():
                matches.append(path)
        return sorted(matches)

    def _file_fallback(self, action: dict) -> dict:
        kind = action["kind"]
        params = action.get("params") or {}
        root = self.sandbox_dir

        if kind == "file_find":
            pattern = str(params.get("pattern") or params.get("query") or "")
            matches = [self._rel(p) for p in self._find_matches(pattern)]
            return _step(True, action,
                         "\n".join(matches) if matches
                         else f"'{pattern}' naam ki koi file nahi mili.",
                         {"matches": matches, "count": len(matches),
                          "pattern": pattern})

        if kind == "file_list":
            target = self._inside(str(params.get("path", ".")))
            if target is None:
                return _step(False, action, "", {},
                             "Path sandbox ke bahar hai, reject.")
            if not target.exists():
                return _step(False, action, "", {},
                             f"Folder nahi mila: {params.get('path', '.')}")
            entries = sorted(
                self._rel(p) + ("/" if p.is_dir() else "")
                for p in target.iterdir() if p.name != ".trash")
            return _step(True, action, "\n".join(entries),
                         {"entries": entries, "count": len(entries)})

        if kind == "file_read":
            target = self._inside(str(params.get("path", "")))
            if target is None:
                return _step(False, action, "", {},
                             "Path sandbox ke bahar hai, reject.")
            if not target.is_file():
                # sirf naam diya ho to sandbox me dhundho
                found = [p for p in self._find_matches(target.name)
                         if p.name == target.name]
                if len(found) == 1:
                    target = found[0]
                else:
                    return _step(False, action, "", {},
                                 f"File nahi mili: {params.get('path')}")
            text = target.read_text(encoding="utf-8", errors="replace")
            return _step(True, action, text[:20000],
                         {"path": self._rel(target), "chars": len(text),
                          "truncated": len(text) > 20000})

        if kind == "file_write":
            target = self._inside(str(params.get("path", "")))
            if target is None or not params.get("path"):
                return _step(False, action, "", {},
                             "Path sandbox ke bahar hai ya khaali hai, reject.")
            target.parent.mkdir(parents=True, exist_ok=True)
            content = str(params.get("content", ""))
            target.write_text(content, encoding="utf-8")
            return _step(True, action,
                         f"{self._rel(target)} me {len(content)} character likhe.",
                         {"path": self._rel(target), "chars": len(content)})

        if kind == "file_rename":
            old_raw = str(params.get("old", ""))
            new_raw = str(params.get("new", ""))
            if not old_raw or not new_raw:
                return _step(False, action, "", {},
                             "Rename ke liye purana aur naya dono naam chahiye.")
            old_path = self._inside(old_raw)
            if old_path is None:
                return _step(False, action, "", {},
                             "Purana path sandbox ke bahar hai, reject.")
            if not old_path.is_file():
                found = [p for p in self._find_matches(Path(old_raw).name)
                         if p.name == Path(old_raw).name]
                if len(found) == 1:
                    old_path = found[0]
                elif len(found) > 1:
                    return _step(False, action, "", {},
                                 f"'{old_raw}' naam ki {len(found)} files hain, "
                                 "kaunsi badlu samajh nahi aaya.")
                else:
                    return _step(False, action, "", {},
                                 f"File nahi mili: {old_raw}")
            if "/" in new_raw:
                new_path = self._inside(new_raw)
            else:
                new_path = old_path.parent / new_raw
            if new_path is None or self._inside(str(new_path)) is None:
                return _step(False, action, "", {},
                             "Naya path sandbox ke bahar hai, reject.")
            if new_path.exists():
                return _step(False, action, "", {},
                             f"'{new_raw}' pehle se hai, overwrite nahi karunga.")
            new_path.parent.mkdir(parents=True, exist_ok=True)
            old_rel = self._rel(old_path)
            old_path.rename(new_path)
            return _step(True, action,
                         f"Naam badal gaya: {old_rel} → {self._rel(new_path)}",
                         {"old": old_rel, "new": self._rel(new_path)})

        if kind == "file_delete":
            target = self._inside(str(params.get("path", "")))
            if target is None:
                return _step(False, action, "", {},
                             "Path sandbox ke bahar hai, reject.")
            if not target.is_file():
                found = [p for p in self._find_matches(target.name)
                         if p.name == target.name]
                if len(found) == 1:
                    target = found[0]
                else:
                    return _step(False, action, "", {},
                                 f"File nahi mili: {params.get('path')}")
            trash = root / ".trash"
            trash.mkdir(parents=True, exist_ok=True)
            dest = trash / f"{target.name}.{int(time.time())}"
            rel = self._rel(target)
            target.rename(dest)
            return _step(True, action,
                         f"{rel} trash me gaya (asli delete nahi hua).",
                         {"path": rel, "trash_path": self._rel(dest),
                          "deleted": False})

        return _step(False, action, "", {}, f"Unknown file action: {kind}")

    def _mail_draft(self, action: dict) -> dict:
        params = action.get("params") or {}
        recipient = str(params.get("recipient") or params.get("to") or "")
        subject = str(params.get("subject") or "(koi subject nahi)")
        body = str(params.get("body") or "")
        drafts = self.sandbox_dir / "drafts"
        drafts.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        slug = re.sub(r"[^A-Za-z0-9]+", "-", recipient or "draft").strip("-")
        path = drafts / f"{stamp}-{slug}.eml"
        counter = 1
        while path.exists():
            counter += 1
            path = drafts / f"{stamp}-{slug}-{counter}.eml"
        path.write_text(
            f"To: {recipient}\nSubject: {subject}\n"
            "X-Sarix-Status: draft-not-sent\n\n"
            f"{body}\n", encoding="utf-8")
        return _step(True, action,
                     f"Draft ban gaya: {self._rel(path)} — bheja NAHI gaya.",
                     {"draft_path": self._rel(path), "recipient": recipient,
                      "subject": subject, "sent": False})

    # -- web -----------------------------------------------------------------
    def _web(self, action: dict) -> dict:
        params = action.get("params") or {}
        url = str(params.get("url", ""))
        query = str(params.get("query", ""))
        if not url:
            return _step(False, action, "", {}, "URL nahi mila.")
        if _browser_mod is not None:
            try:
                if action["kind"] == "web_extract" and hasattr(_browser_mod, "extract"):
                    result = _browser_mod.extract(url, query or None)
                else:
                    result = _browser_mod.fetch_page(url)
                if isinstance(result, dict) and "ok" in result:
                    text = str(result.get("text") or result.get("content")
                               or result.get("output") or "")
                    return _step(bool(result.get("ok")), action, text[:20000],
                                 {"url": url,
                                  "title": result.get("title", ""),
                                  "links": result.get("links", []),
                                  "chars": len(text)},
                                 result.get("error"))
            except Exception:
                pass  # browser_op crash — apna fallback chalao
        return self._web_fallback(action, url)

    def _web_fallback(self, action: dict, url: str) -> dict:
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "Sarix/0.1 (local)"})
            with urllib.request.urlopen(request, timeout=10) as response:
                raw = response.read(500_000)
                charset = response.headers.get_content_charset() or "utf-8"
            html = raw.decode(charset, errors="replace")
        except Exception as exc:
            return _step(False, action, "", {"url": url},
                         f"Fetch fail: {type(exc).__name__}: {exc}")
        parser = _TextExtractor()
        try:
            parser.feed(html)
        except Exception:
            pass
        text = "\n".join(parser.lines).strip() or html[:2000]
        return _step(True, action, text[:20000],
                     {"url": url, "title": parser.title,
                      "links": parser.links, "chars": len(text)})

    # -- verifier -------------------------------------------------------------
    def _verify(self, intent: dict, steps: list[dict]) -> tuple[bool, str]:
        name = intent.get("intent", "unknown")
        if not steps:
            return False, "koi step chala hi nahi"
        last = steps[-1]
        if name == "stop":
            return True, ""
        if name == "file_find":
            for step in reversed(steps):
                if step["action"]["kind"] == "file_find":
                    matches = (step.get("data") or {}).get("matches")
                    if matches is None:  # linux_op output se andaza
                        return bool(step["ok"] and step["output"].strip()), \
                            "koi file nahi mili"
                    return bool(matches), "koi file nahi mili"
            return False, "find step nahi chala"
        if name == "file_rename":
            data = last.get("data") or {}
            new_rel = data.get("new") or (last["action"]["params"].get("new", ""))
            old_rel = data.get("old") or (last["action"]["params"].get("old", ""))
            new_path = self._inside(str(new_rel))
            old_path = self._inside(str(old_rel))
            ok = bool(last["ok"] and new_path and new_path.exists()
                      and not (old_path and old_path.exists()
                               and old_path != new_path))
            return ok, "rename verify nahi hua (nayi file check karo)"
        if name == "mail_draft":
            data = last.get("data") or {}
            draft = self._inside(str(data.get("draft_path", "")))
            ok = bool(last["ok"] and data.get("sent") is False
                      and draft and draft.exists())
            return ok, "draft verify nahi hua"
        if name in {"web_extract", "web_fetch"}:
            return bool(last["ok"] and last["output"].strip()), \
                "page se text nahi aaya"
        if name == "file_delete":
            data = last.get("data") or {}
            target = self._inside(str(data.get("path", "")))
            return bool(last["ok"] and target and not target.exists()), \
                "delete verify nahi hua"
        if name == "file_write":
            data = last.get("data") or {}
            target = self._inside(str(data.get("path", "")))
            return bool(last["ok"] and target and target.exists()), \
                "write verify nahi hua"
        return bool(all(s["ok"] for s in steps)), "koi step fail hua"

    # -- main loop -------------------------------------------------------------
    def do(self, task: str) -> dict:
        started = time.perf_counter()
        intent = self.parse_intent(task)
        candidates = self.score_plans(self.plan_candidates(intent))
        plan = candidates[0] if candidates else []

        def finish(ok: bool, steps: list[dict], summary: str) -> dict:
            seconds = time.perf_counter() - started
            self._audit({"event": "task_end", "task": task,
                         "intent": intent.get("intent"), "ok": ok,
                         "summary": summary, "seconds": round(seconds, 4)})
            return {"ok": ok, "task": task, "intent": intent, "plan": plan,
                    "steps": steps, "seconds": seconds, "summary": summary}

        if intent.get("intent") == "unknown" or not plan:
            return finish(False, [],
                          f"Samajh nahi aaya, kuch execute nahi kiya: {task!r}")

        if self.dry_run:
            lines = "; ".join(
                f"{i}. {a['description']}" for i, a in enumerate(plan, 1))
            note = " Kill switch tripped hai, asal run rukega." \
                if self.kill_tripped() else ""
            return finish(True, [],
                          f"Dry-run: plan taiyaar hai, kuch execute nahi "
                          f"kiya ({len(plan)} step) — {lines}.{note}")

        self._audit({"event": "task_start", "task": task,
                     "intent": intent.get("intent"),
                     "plan": [a["kind"] for a in plan]})

        steps: list[dict] = []
        attempt = 0
        while True:
            current = candidates[attempt]
            blocked_summary = None
            for action in current:
                # 1) kill switch — har step se pehle
                if self.kill_tripped():
                    steps.append(_step(
                        False, action, "", {},
                        "Kill switch tripped hai, step roka gaya."))
                    blocked_summary = ("Kill switch tripped hai, ruk gaya "
                                       "step se pehle.")
                    break
                # 2) path safety — dispatch se pehle core khud check karta hai
                violation = self._path_violation(action)
                if violation:
                    steps.append(_step(False, action, "", {}, violation))
                    blocked_summary = violation
                    break
                # 3) policy — har action se pehle
                decision = self.decide(action)
                if decision["needs_approval"]:
                    approved = False
                    if self.approve_fn is not None:
                        try:
                            approved = bool(self.approve_fn(action))
                        except Exception:
                            approved = False
                    if not approved:
                        reason = ("approval pending hai" if self.approve_fn is None
                                  else "approval nahi mila")
                        steps.append(_step(
                            False, action, "",
                            {"approval_pending": self.approve_fn is None,
                             "tier": decision["tier"]},
                            f"Approval pending: {action['description']} "
                            f"({decision['reason']})"))
                        blocked_summary = (
                            f"{reason.capitalize()}, step roka gaya: "
                            f"{action['description']} — approve karne par "
                            "hi chalega.")
                        break
                elif not decision["allowed"]:
                    steps.append(_step(
                        False, action, "", {"tier": decision["tier"]},
                        f"Policy blocked ({decision['tier']}): "
                        f"{decision['reason']}"))
                    blocked_summary = (f"Policy ne roka ({decision['tier']}): "
                                       f"{decision['reason']}")
                    break
                # 4) execute
                result = self._execute_action(action)
                steps.append(result)
                self._audit({"event": "step", "task": task,
                             "kind": action["kind"], "ok": result["ok"],
                             "error": result["error"]})
                if not result["ok"]:
                    break

            if blocked_summary:
                return finish(False, steps, blocked_summary)

            verified, why = self._verify(intent, steps)
            if verified:
                return finish(True, steps, self._success_summary(intent, steps))

            # Verifier fail: sirf read-only plan ho to agla candidate try karo.
            attempt += 1
            read_only = all(a["kind"] in READ_ONLY_KINDS for a in current)
            if not read_only or attempt >= len(candidates) or attempt > 2:
                last_error = steps[-1]["error"] if steps else None
                summary = last_error or f"Kaam verify nahi hua: {why}."
                if intent.get("intent") == "file_find":
                    summary = "Koi file nahi mili."
                return finish(False, steps, summary)
            plan = candidates[attempt]

    @staticmethod
    def _success_summary(intent: dict, steps: list[dict]) -> str:
        name = intent.get("intent")
        last = steps[-1]
        data = last.get("data") or {}
        if name == "stop":
            return "Ruk gaya, kuch execute nahi kiya."
        if name == "file_find":
            matches = data.get("matches")
            if matches:
                return f"Mil gayi: {', '.join(matches)} ({len(matches)} file)."
            return f"Mil gayi: {last['output'].strip()}"
        if name == "file_rename":
            return last["output"] or "Naam badal gaya."
        if name == "mail_draft":
            return (f"Draft ban gaya: {data.get('draft_path', '')} — "
                    "bheja NAHI gaya.")
        if name in {"web_extract", "web_fetch"}:
            title = data.get("title") or data.get("url", "")
            return f"Data nikal aaya: {title} ({data.get('chars', 0)} character)."
        return last["output"] or "Ho gaya."


class _TextExtractor(HTMLParser):
    """Stdlib HTML se title/text/links nikalne wala chhota parser."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self.links: list[dict] = []
        self.title = ""
        self._in_title = False
        self._skip = 0
        self._link_href = None
        self._link_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript"}:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "a":
            self._link_href = dict(attrs).get("href", "")
            self._link_text = []

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript"} and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == "a" and self._link_href is not None:
            self.links.append({"text": " ".join(self._link_text).strip(),
                               "href": self._link_href})
            self._link_href = None

    def handle_data(self, data):
        text = " ".join(data.split())
        if not text or self._skip:
            return
        if self._in_title:
            self.title = text
        if self._link_href is not None:
            self._link_text.append(text)
        self.lines.append(text)
