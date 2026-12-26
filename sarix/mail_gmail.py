"""Sarix Gmail API mail adapter (Wave 3, Lane 6) -- approval-gated.

Same three gates as the Wave 2 SMTP transport (``sarix/mail_transport.py``),
ALL required before anything leaves the machine:

1. **Config.** An OAuth access token from ``SARIX_GMAIL_ACCESS_TOKEN`` or a
   token file named by ``SARIX_GMAIL_TOKEN_FILE`` (JSON ``{"access_token":
   ...}`` or plain text), plus a sender address (``SARIX_GMAIL_FROM``).
   The token value is never printed, logged, put in a result dict, a repr,
   or an error message. Without a token a real send fails honestly; it
   never reports a fake ``sent``.
2. **Approval.** ``mail_send`` must classify T2 / needs-approval in the
   policy engine (fail-closed otherwise), and either an ``approve_fn``
   returns exactly ``True`` for the exact message or ``approval_token`` is
   a valid HMAC over the exact message fingerprint keyed by
   ``SARIX_MAIL_APPROVAL_SECRET`` (same scheme as SMTP).
3. **Explicit ``dry_run=False``.** Default is ``True``; only the literal
   ``False`` attempts a real send. A dry run needs no token and no
   approval, because nothing is sent and no network call is made.

Honest limits
-------------
- This adapter consumes a ready OAuth *access token*; it does not run the
  OAuth consent flow and does not refresh expired tokens (access tokens
  typically live ~1 hour). Obtaining/refreshing the token is the user's
  setup step -- see ``docs/MAIL.md``. The token needs the
  ``https://www.googleapis.com/auth/gmail.send`` scope.
- ``sent=True`` is reported only when the Gmail API answers 2xx *and*
  returns a message ``id``. Anything else is a failure, never success.
- No Bcc parameter (every recipient is visible to the approver), no
  payment path of any kind.

Python 3.12, standard library only.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import ssl
import stat
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from .mail_transport import (
    AttachmentInput,
    build_message,
    message_fingerprint,
    validate_address,
    _validate_recipients,
    _normalize_attachments,
)
from .policy import PolicyEngine, mask_secrets

__all__ = [
    "GmailConfig",
    "GmailConfigError",
    "GmailMailTransport",
    "build_raw_message",
    "encode_raw",
    "GMAIL_SEND_ENDPOINT",
]

ENV_TOKEN = "SARIX_GMAIL_ACCESS_TOKEN"
ENV_TOKEN_FILE = "SARIX_GMAIL_TOKEN_FILE"
ENV_FROM = "SARIX_GMAIL_FROM"
ENV_USER_ID = "SARIX_GMAIL_USER_ID"
ENV_APPROVAL_SECRET = "SARIX_MAIL_APPROVAL_SECRET"

GMAIL_SEND_ENDPOINT = (
    "https://gmail.googleapis.com/gmail/v1/users/{user_id}/messages/send"
)

_USER_ID_RE = re.compile(r"^[A-Za-z0-9@._+\-]+$")


class GmailConfigError(ValueError):
    """Gmail configuration is missing or invalid.

    Messages name environment variables / file paths only -- never values.
    """


def encode_raw(message_bytes: bytes) -> str:
    """base64url-encode raw RFC 5322 bytes the way the Gmail API expects."""
    if not isinstance(message_bytes, (bytes, bytearray)) or not message_bytes:
        raise ValueError("raw message must be non-empty bytes")
    return base64.urlsafe_b64encode(bytes(message_bytes)).decode("ascii")


def build_raw_message(
    *,
    from_addr: str,
    to: Any,
    subject: str,
    body: str,
    cc: Optional[Any] = None,
    attachments: Optional[Sequence[AttachmentInput]] = None,
) -> str:
    """Build + validate a message, return its Gmail ``raw`` payload string.

    Pure: sends nothing, touches no network. All Wave 2 validation applies
    (bare addresses, header-injection rejection, attachment caps).
    """
    msg = build_message(
        from_addr=from_addr, to=to, cc=cc,
        subject=subject, body=body, attachments=attachments,
    )
    return encode_raw(msg.as_bytes())


def _validate_token(token: Any, source: str) -> str:
    if not isinstance(token, str) or not token.strip():
        raise GmailConfigError(f"Gmail access token missing ({source})")
    token = token.strip()
    if any(ch.isspace() for ch in token) or "\0" in token:
        # A token with whitespace/CR/LF could smuggle extra HTTP headers.
        raise GmailConfigError(
            f"Gmail access token from {source} contains whitespace/control "
            "characters; refusing to use it"
        )
    return token


def _read_token_file(path: str) -> str:
    p = Path(path).expanduser()
    if not p.is_file():
        raise GmailConfigError(f"Gmail token file does not exist: {p}")
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise GmailConfigError(
            f"Gmail token file unreadable: {p} ({type(exc).__name__})"
        ) from None
    text = text.strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            raise GmailConfigError(
                f"Gmail token file is not valid JSON: {p}"
            ) from None
        if not isinstance(data, dict) or "access_token" not in data:
            raise GmailConfigError(
                f'Gmail token file JSON has no "access_token" key: {p}'
            )
        return _validate_token(data["access_token"], f"token file {p}")
    return _validate_token(text, f"token file {p}")


@dataclass(frozen=True)
class GmailConfig:
    """Gmail API settings. ``access_token`` never appears in repr/str."""

    from_addr: str
    access_token: str = field(repr=False)
    user_id: str = "me"
    token_source: str = "direct"  # env | file | direct (name only, no value)
    timeout: float = 30.0

    def __post_init__(self) -> None:
        try:
            sender = validate_address(self.from_addr, "from")
        except ValueError as exc:
            raise GmailConfigError(str(exc)) from None
        object.__setattr__(self, "from_addr", sender)
        object.__setattr__(
            self, "access_token",
            _validate_token(self.access_token, self.token_source),
        )
        if not isinstance(self.user_id, str) or not _USER_ID_RE.match(self.user_id):
            raise GmailConfigError(
                "Gmail user_id must be 'me' or a bare address-like id "
                "(no slashes, spaces or URL characters)"
            )

    def __repr__(self) -> str:  # token deliberately absent
        return (
            f"GmailConfig(from_addr={self.from_addr!r}, "
            f"user_id={self.user_id!r}, token_source={self.token_source!r}, "
            f"access_token='***REDACTED***')"
        )

    __str__ = __repr__

    @classmethod
    def from_env(cls, environ: Optional[Mapping[str, str]] = None) -> "GmailConfig":
        """Build config from the environment or raise ``GmailConfigError``.

        Token resolution order: ``SARIX_GMAIL_ACCESS_TOKEN`` first, then the
        file named by ``SARIX_GMAIL_TOKEN_FILE``. Errors name variables and
        paths only -- never token values.
        """
        env = os.environ if environ is None else environ
        from_addr = (env.get(ENV_FROM) or "").strip()
        if not from_addr:
            raise GmailConfigError(
                f"Gmail config missing from environment: {ENV_FROM}"
            )
        token = (env.get(ENV_TOKEN) or "").strip()
        source = "env"
        if not token:
            token_file = (env.get(ENV_TOKEN_FILE) or "").strip()
            if not token_file:
                raise GmailConfigError(
                    "Gmail access token missing: set "
                    f"{ENV_TOKEN} or {ENV_TOKEN_FILE}"
                )
            token = _read_token_file(token_file)
            source = "file"
        return cls(
            from_addr=from_addr,
            access_token=token,
            user_id=(env.get(ENV_USER_ID) or "me").strip() or "me",
            token_source=source,
        )


class GmailMailTransport:
    """Approval-gated Gmail API sender. Dry-run unless told otherwise.

    Parameters mirror ``MailTransport``: ``config`` or ``environ`` for
    config, ``approve_fn`` as the human gate, ``policy`` for the T2 check,
    and ``opener`` -- ``opener(request, timeout=...)`` returning a response
    with ``status``/``read()`` (tests inject a fake; production uses
    :func:`urllib.request.urlopen` over verified TLS).
    """

    def __init__(
        self,
        config: Optional[GmailConfig] = None,
        *,
        environ: Optional[Mapping[str, str]] = None,
        approve_fn: Optional[Callable[[dict], Any]] = None,
        opener: Optional[Callable[..., Any]] = None,
        policy: Optional[PolicyEngine] = None,
    ) -> None:
        self._config = config
        self._environ = environ
        self._approve_fn = approve_fn
        self._opener = opener
        self._policy = policy if policy is not None else PolicyEngine()

    # -- status (no secrets, no network) -----------------------------------

    def config_status(self) -> dict:
        """Report whether config resolves, without exposing the token."""
        env = os.environ if self._environ is None else self._environ
        status: dict[str, Any] = {
            "configured": False,
            "transport": "gmail",
            "from_addr": None,
            "user_id": None,
            "token_source": None,
            "has_token": False,
            "warnings": [],
            "error": None,
        }
        token_file = (env.get(ENV_TOKEN_FILE) or "").strip()
        if token_file and os.name == "posix":
            try:
                mode = stat.S_IMODE(Path(token_file).expanduser().stat().st_mode)
                if mode & 0o077:
                    status["warnings"].append(
                        "token file is readable by group/other; "
                        "run: chmod 600 <token-file>"
                    )
            except OSError:
                pass  # existence is reported by from_env below
        try:
            config = self._config or GmailConfig.from_env(self._environ)
        except GmailConfigError as exc:
            status["error"] = self._sanitize(str(exc), None, None)
            return status
        status.update(
            configured=True,
            from_addr=config.from_addr,
            user_id=config.user_id,
            token_source=config.token_source,
            has_token=True,
        )
        return status

    # -- approval token (human-gate side) -----------------------------------

    def issue_approval_token(self, **message_fields: Any) -> str:
        """Mint an approval token for one exact message.

        Call ONLY after a human approved the exact recipient, subject, body
        and attachments. If the same automatic code path both issues and
        spends the token, the gate means nothing.
        """
        secret = self._approval_secret()
        if not secret:
            raise GmailConfigError(
                f"approval secret missing from environment: {ENV_APPROVAL_SECRET}"
            )
        fingerprint = message_fingerprint(**message_fields)
        return hmac.new(
            secret.encode("utf-8"), fingerprint.encode("ascii"), hashlib.sha256
        ).hexdigest()

    def _approval_secret(self) -> str:
        env = os.environ if self._environ is None else self._environ
        return env.get(ENV_APPROVAL_SECRET) or ""

    def _token_valid(self, token: Any, fingerprint: str) -> bool:
        secret = self._approval_secret()
        if not secret or not isinstance(token, str) or not token:
            return False
        expected = hmac.new(
            secret.encode("utf-8"), fingerprint.encode("ascii"), hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(token, expected)

    # -- sending --------------------------------------------------------------

    def send(
        self,
        *,
        to: Any,
        subject: str,
        body: str,
        cc: Optional[Any] = None,
        attachments: Optional[Sequence[AttachmentInput]] = None,
        from_addr: Optional[str] = None,
        approval_token: Optional[str] = None,
        dry_run: bool = True,
    ) -> dict:
        """Send one mail via Gmail API, or (by default) only validate it.

        Expected failures return ``{"ok": False, "sent": False, ...}`` --
        never a fake success, never containing the access token.
        """
        config: Optional[GmailConfig] = self._config
        config_error: Optional[str] = None
        if config is None:
            try:
                config = GmailConfig.from_env(self._environ)
            except GmailConfigError as exc:
                config_error = str(exc)

        sender = from_addr or (config.from_addr if config else None)
        placeholder_sender = sender is None
        if placeholder_sender:
            sender = "sarix-dry-run@example.invalid"

        result: dict[str, Any] = {
            "ok": False,
            "sent": False,
            "dry_run": dry_run is not False,
            "transport": "gmail",
            "to": [],
            "cc": [],
            "subject": subject if isinstance(subject, str) else "",
            "message_id": None,       # Gmail API message id (real send only)
            "thread_id": None,
            "fingerprint": None,
            "error": None,
            "detail": "",
        }

        try:
            to_list, cc_list = _validate_recipients(to, cc)
            msg = build_message(
                from_addr=sender, to=to_list, cc=cc_list,
                subject=subject, body=body, attachments=attachments,
            )
            fingerprint = message_fingerprint(
                from_addr=sender, to=to_list, cc=cc_list,
                subject=subject, body=body, attachments=attachments,
            )
        except (ValueError, OSError) as exc:
            result["error"] = self._sanitize(str(exc), config, approval_token)
            result["detail"] = "message rejected before any send attempt; nothing sent"
            return result

        result.update(to=to_list, cc=cc_list, fingerprint=fingerprint)

        # Gate 3: dry-run default. Only the literal False goes further.
        if dry_run is not False:
            result["ok"] = True
            result["detail"] = (
                "dry-run: message built and validated, NOT sent"
                + (" (placeholder sender; no Gmail config)" if placeholder_sender else "")
            )
            return result

        # Gate 1: config (token + sender) must exist.
        if config is None:
            result["error"] = self._sanitize(
                config_error or "Gmail config missing from environment",
                None, approval_token)
            result["detail"] = "real send refused: no Gmail config/token; nothing sent"
            return result
        if placeholder_sender or sender.lower() != config.from_addr.lower():
            result["error"] = (
                "from_addr must be the configured sender "
                f"({config.from_addr}); spoofing another identity is refused"
            )
            result["detail"] = "real send refused: sender mismatch; nothing sent"
            return result

        # Policy: mail_send must classify T2 / needs-approval, fail-closed.
        action = {
            "kind": "mail_send",
            "params": {
                "transport": "gmail",
                "from": sender, "to": to_list, "cc": cc_list,
                "subject": subject, "body": body,
                "attachments": [name for name, _c, _m, _s
                                in _normalize_attachments(attachments)],
                "fingerprint": fingerprint,
            },
            "description": f"send mail via Gmail to {', '.join(to_list)}: {subject}",
        }
        decision = self._policy.decide(action)
        if decision.get("tier") != "T2" or not decision.get("needs_approval"):
            result["error"] = (
                "policy did not classify mail_send as T2/needs-approval "
                f"(got tier={decision.get('tier')!r}); fail-closed, nothing sent"
            )
            return result

        # Gate 2: human approval -- approve_fn if wired, else token.
        if self._approve_fn is not None:
            try:
                approved = self._approve_fn(action) is True
            except Exception as exc:  # a broken gate is a closed gate
                result["error"] = self._sanitize(
                    f"approval check raised {type(exc).__name__}: {exc}",
                    config, approval_token)
                result["detail"] = "real send refused: approval gate error; nothing sent"
                return result
            if not approved:
                result["error"] = "human approval not given (T2); nothing sent"
                return result
        elif not self._token_valid(approval_token, fingerprint):
            result["error"] = (
                "valid approval token required (T2): token missing, invalid, "
                "for a different message, or "
                f"{ENV_APPROVAL_SECRET} not configured; nothing sent"
            )
            return result

        # All three gates passed: call the Gmail API.
        return self._deliver(config, msg, result, approval_token)

    # -- Gmail API delivery ---------------------------------------------------

    def _deliver(
        self,
        config: GmailConfig,
        msg: EmailMessage,
        result: dict,
        approval_token: Optional[str],
    ) -> dict:
        url = GMAIL_SEND_ENDPOINT.format(
            user_id=urllib.parse.quote(config.user_id, safe="@._+-")
        )
        payload = json.dumps({"raw": encode_raw(msg.as_bytes())}).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {config.access_token}",
                "Content-Type": "application/json",
            },
        )
        opener = self._opener or self._default_opener
        try:
            response = opener(request, timeout=config.timeout)
            status = int(getattr(response, "status", 200))
            raw_body = response.read() or b""
            if isinstance(raw_body, str):
                raw_body = raw_body.encode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = (exc.read() or b"").decode("utf-8", "replace")[:500]
            except Exception:
                pass
            result["error"] = self._sanitize(
                f"Gmail API HTTP {exc.code}: {detail or exc.reason}",
                config, approval_token)
            result["detail"] = "Gmail API refused the send; message not sent"
            return result
        except Exception as exc:  # URLError, timeout, TLS, fake-opener errors
            result["error"] = self._sanitize(
                f"Gmail API call failed ({type(exc).__name__}): {exc}",
                config, approval_token)
            result["detail"] = "Gmail API delivery failed; message not sent"
            return result

        if not (200 <= status < 300):
            result["error"] = self._sanitize(
                f"Gmail API HTTP {status}: "
                + raw_body.decode("utf-8", "replace")[:500],
                config, approval_token)
            result["detail"] = "Gmail API refused the send; message not sent"
            return result

        try:
            data = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except (ValueError, UnicodeDecodeError):
            data = {}
        message_id = data.get("id") if isinstance(data, dict) else None
        if not message_id:
            # 2xx without an id is ambiguous -- never claim success.
            result["error"] = (
                "Gmail API returned success status without a message id; "
                "treating as NOT sent (verify in mailbox before retrying)"
            )
            return result

        result["ok"] = True
        result["sent"] = True
        result["message_id"] = str(message_id)
        thread_id = data.get("threadId")
        result["thread_id"] = str(thread_id) if thread_id else None
        result["detail"] = (
            "sent via Gmail API to "
            + ", ".join(result["to"] + result["cc"])
        )
        return result

    @staticmethod
    def _default_opener(request: urllib.request.Request, timeout: float = 30.0):
        context = ssl.create_default_context()
        return urllib.request.urlopen(request, timeout=timeout, context=context)

    def _sanitize(
        self,
        text: str,
        config: Optional[GmailConfig],
        approval_token: Optional[str],
    ) -> str:
        secrets = [self._approval_secret(), approval_token or ""]
        if config is not None:
            secrets.append(config.access_token)
        for secret in secrets:
            if secret:
                text = text.replace(secret, "***REDACTED***")
        return mask_secrets(text)
