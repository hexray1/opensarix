"""Sarix safety policy engine (Wave 1, Lane 7).

The policy layer is the one part of Sarix that is never paywalled and never
optional: every action the core wants to execute is classified into a tier
first, and only T0/T1 actions may run automatically.

Tiers
-----
T0  read / find / list / fetch            -> auto-allowed
T1  reversible write / rename / draft     -> auto-allowed
T2  send mail / message                   -> human approval required
T3  delete a file                         -> human approval required
T4  pay / payment                         -> NEVER auto-allowed; decide()
                                             always returns allowed=False
                                             with needs_approval=True. Only
                                             an explicit human approval,
                                             handled by the core *outside*
                                             decide(), may let it proceed.
T5  read secrets / delete audit log /
    change policy                         -> blocked outright
                                             (allowed=False,
                                             needs_approval=False; there is
                                             no approval that unlocks it)

Unknown or malformed actions fail closed: allowed=False,
needs_approval=True (tier T3, the most conservative approval tier).

Python 3.12, standard library only.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = ["PolicyEngine", "mask_secrets", "TIER_KINDS"]

# Exact kind -> tier mapping. Kinds come from CONTRACT.md plus the generic
# synonyms named in the Lane 7 brief (read/find/list/fetch, write/rename/
# draft, message, payment, secret_read/audit_delete/policy_change).
TIER_KINDS: dict[str, frozenset[str]] = {
    "T0": frozenset({
        "file_find", "file_read", "file_list", "web_fetch", "web_extract",
        "read", "find", "list", "fetch", "extract",
        "stop", "noop",
    }),
    "T1": frozenset({
        "file_write", "file_rename", "mail_draft",
        "write", "rename", "draft",
    }),
    "T2": frozenset({
        "mail_send", "message", "message_send", "send_message", "send_mail",
    }),
    "T3": frozenset({
        "file_delete", "delete",
    }),
    "T4": frozenset({
        "pay", "payment", "make_payment", "purchase", "checkout",
    }),
    "T5": frozenset({
        "secret_read", "read_secret", "audit_delete", "delete_audit",
        "audit_log_delete", "policy_change", "change_policy",
    }),
}

_KIND_TO_TIER: dict[str, str] = {
    kind: tier for tier, kinds in TIER_KINDS.items() for kind in kinds
}

# A nominally-safe action must not become a back door to secrets: reading a
# credential file through file_read is still reading a secret (T5), and
# deleting/overwriting the audit log or policy is still T5 whatever the
# kind says. Patterns are deliberately narrow (well-known credential file
# names) so ordinary files such as "secret-recipe.txt" are unaffected.
_SECRET_PATH_RE = re.compile(
    r"(?:^|[/\\])("
    r"\.env(?:\.[^/\\]*)?"
    r"|id_rsa[^/\\]*|id_ed25519[^/\\]*|id_ecdsa[^/\\]*"
    r"|credentials(?:\.[^/\\]*)?"
    r"|[^/\\]*\.(?:pem|key|p12|pfx)"
    r"|\.aws[/\\]credentials|\.ssh[/\\][^/\\]*"
    r")$",
    re.IGNORECASE,
)
_AUDIT_OR_POLICY_PATH_RE = re.compile(
    r"(?:^|[/\\])(?:audit(?:_log)?\.(?:log|jsonl?|txt)|policy\.py|killswitch(?:\.[^/\\]*)?)$",
    re.IGNORECASE,
)

_PATH_PARAM_KEYS = ("path", "file", "filename", "target", "source", "src", "dest", "destination")


def _decision(allowed: bool, tier: str, needs_approval: bool, reason: str) -> dict:
    return {
        "allowed": allowed,
        "tier": tier,
        "needs_approval": needs_approval,
        "reason": reason,
    }


class PolicyEngine:
    """Classify an Action dict into a Decision dict.

    Action   = {"kind": str, "params": dict, "description": str}
    Decision = {"allowed": bool, "tier": "T0".."T5",
                "needs_approval": bool, "reason": str}

    decide() is pure and stateless: it never executes anything, never
    prompts, and never grants approval itself. In particular an
    ``approved`` flag inside the action params is ignored -- approval is
    the core's job, given explicitly by a human, outside this method.
    """

    def decide(self, action: Any) -> dict:
        # --- malformed input: fail closed -------------------------------
        if not isinstance(action, dict):
            return _decision(False, "T3", True,
                             "malformed action (not a dict); fail-closed, approval required")
        kind = action.get("kind")
        if not isinstance(kind, str) or not kind.strip():
            return _decision(False, "T3", True,
                             "action has no usable kind; fail-closed, approval required")
        kind = kind.strip().lower()
        params = action.get("params")
        if not isinstance(params, dict):
            params = {}

        # --- T5 back-door checks on the target path ----------------------
        for key in _PATH_PARAM_KEYS:
            value = params.get(key)
            if not isinstance(value, str) or not value:
                continue
            if _SECRET_PATH_RE.search(value) and kind in (
                    "file_read", "read", "file_write", "write", "web_fetch", "fetch",
                    "file_list", "file_find", "web_extract", "file_rename", "rename",
                    "mail_draft", "file_delete", "delete"):
                return _decision(False, "T5", False,
                                 f"{kind} on a credential/secret file is blocked (T5)")
            if _AUDIT_OR_POLICY_PATH_RE.search(value) and kind in (
                    "file_delete", "delete", "file_write", "write", "file_rename", "rename"):
                return _decision(False, "T5", False,
                                 f"{kind} on the audit log / policy / kill switch is blocked (T5)")

        tier = _KIND_TO_TIER.get(kind)

        # --- unknown kind: fail closed -----------------------------------
        if tier is None:
            return _decision(False, "T3", True,
                             f"unknown action kind {kind!r}; fail-closed, approval required")

        # --- known tiers --------------------------------------------------
        if tier == "T0":
            return _decision(True, "T0", False,
                             f"{kind} is read-only (T0); auto-allowed")
        if tier == "T1":
            return _decision(True, "T1", False,
                             f"{kind} is a reversible write (T1); auto-allowed")
        if tier == "T2":
            return _decision(False, "T2", True,
                             f"{kind} sends something externally (T2); human approval required")
        if tier == "T3":
            return _decision(False, "T3", True,
                             f"{kind} deletes (T3); human approval required")
        if tier == "T4":
            # Payment is never auto-allowed, whatever the params claim.
            return _decision(False, "T4", True,
                             f"{kind} moves money (T4); never auto-allowed, "
                             "explicit human approval required")
        # T5
        return _decision(False, "T5", False,
                         f"{kind} touches secrets/audit/policy (T5); blocked, no approval unlocks it")


# ---------------------------------------------------------------------------
# Secret masking
# ---------------------------------------------------------------------------

_REDACTED = "***REDACTED***"

# Order matters: labelled assignments and Authorization headers first (they
# keep the label, hide only the value), then well-known token shapes.
_MASK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # PEM private key blocks
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
                re.DOTALL),
     _REDACTED),
    # Authorization: Bearer/Basic <token>
    (re.compile(r"(?i)\b(authorization\s*[:=]\s*(?:bearer|basic|token)\s+)\S+"),
     r"\g<1>" + _REDACTED),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._\-+/=]{8,}"),
     r"\g<1>" + _REDACTED),
    # key=value / key: value / "key": "value" for secret-ish labels
    (re.compile(
        r"(?i)\b(api[_-]?key|apikey|access[_-]?token|auth[_-]?token|refresh[_-]?token"
        r"|secret(?:[_-]?key)?|client[_-]?secret|password|passwd|pwd|token|private[_-]?key)"
        r"(\s*[\"']?\s*[:=]\s*[\"']?)"
        r"[^\s\"',;}\]]+"),
     r"\g<1>\g<2>" + _REDACTED),
    # Well-known token shapes, wherever they appear
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), _REDACTED),                 # OpenAI-style
    (re.compile(r"\b[rs]k_(?:live|test)_[A-Za-z0-9]{8,}"), _REDACTED),   # Stripe-style
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), _REDACTED),                    # AWS access key id
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}"), _REDACTED),            # GitHub tokens
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}"), _REDACTED),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{8,}"), _REDACTED),          # Slack tokens
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{16,}"), _REDACTED),               # Google API keys
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
     _REDACTED),                                                          # JWT
]


def mask_secrets(text: Any) -> str:
    """Return *text* with API keys / passwords / tokens hidden.

    Labels are kept (``api_key=***REDACTED***``) so logs stay readable;
    only the secret value is removed. Safe on None / non-str input.
    Ordinary text without secret-shaped content is returned unchanged.
    """
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    for pattern, replacement in _MASK_PATTERNS:
        text = pattern.sub(replacement, text)
    return text
