"""Sarix mail transport (Wave 2, Lane 7) -- SMTP, approval-gated.

Sending mail is a Tier T2 action in ``sarix/policy.py``: it never runs
automatically and always needs explicit human approval of the exact
recipient and exact final text. This module is the transport half of that
rule; drafting stays a separate, reversible T1 step.

Three gates, ALL required before anything leaves the machine
-------------------------------------------------------------
1. **Config from the environment.** ``SARIX_SMTP_HOST``,
   ``SARIX_SMTP_USER`` and ``SARIX_SMTP_PASSWORD`` must be set (plus
   optional ``SARIX_SMTP_PORT`` / ``SARIX_SMTP_FROM`` /
   ``SARIX_SMTP_SECURITY``). Credentials are read from the environment
   only -- never hard-coded, never printed, never logged, never put in a
   result dict or an error message. Without config the send fails
   honestly; it never reports a fake ``sent``.
2. **Approval.** Either an ``approve_fn`` (the core's human gate) returns
   exactly ``True`` for the exact message, or ``approval_token`` is a
   valid HMAC over the exact message fingerprint keyed by
   ``SARIX_MAIL_APPROVAL_SECRET`` (see :meth:`MailTransport.issue_approval_token`).
   The policy engine is also consulted: ``mail_send`` must classify as
   T2 / needs-approval, otherwise the send is blocked fail-closed.
3. **Explicit ``dry_run=False``.** ``dry_run`` defaults to ``True`` on
   every call. Only the literal ``dry_run=False`` attempts a real send;
   anything else builds and validates the message and reports
   ``sent=False``. A dry run needs no config and no approval, because
   nothing is sent.

Payment: there is NO payment path in this module
-------------------------------------------------
No pay / checkout / purchase function exists here, and mail approval is
not payment approval. Moving money is Tier T4 in the policy engine --
never auto-allowed -- and belongs to a separate, separately approved
flow that this transport cannot trigger, shortcut, or impersonate.

Other safety properties
-----------------------
- Recipients must be bare addresses (``name@example.com``); display-name
  forms, lists smuggled into one string, and malformed addresses are
  rejected. CR/LF/NUL in any header field (subject, addresses,
  attachment filename) is rejected -- header injection cannot add
  ``Bcc:`` or a second message. There is deliberately no Bcc parameter:
  every recipient is visible to the approver.
- The real-send ``From`` must be the configured sender; a caller cannot
  spoof a different identity through this adapter.
- TLS by default (STARTTLS on 587, implicit SSL on 465). Plain
  ``security="none"`` login is refused for non-localhost hosts, and a
  failed STARTTLS never falls back to plaintext.
- ``sent=True`` is reported only after the SMTP server accepted the
  message for every recipient. Partial refusal is reported as failure
  with ``partial=True`` and the refused list -- never as success.

Python 3.12, standard library only.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import os
import re
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence, Union

from .policy import PolicyEngine, mask_secrets

__all__ = [
    "MailConfig",
    "MailConfigError",
    "MailTransport",
    "build_message",
    "validate_address",
    "message_fingerprint",
]

# Environment variable names (values are never printed anywhere).
ENV_HOST = "SARIX_SMTP_HOST"
ENV_PORT = "SARIX_SMTP_PORT"
ENV_USER = "SARIX_SMTP_USER"
ENV_PASSWORD = "SARIX_SMTP_PASSWORD"
ENV_FROM = "SARIX_SMTP_FROM"
ENV_SECURITY = "SARIX_SMTP_SECURITY"  # starttls (default) | ssl | none
ENV_APPROVAL_SECRET = "SARIX_MAIL_APPROVAL_SECRET"

MAX_RECIPIENTS = 20
MAX_SUBJECT_CHARS = 200
MAX_BODY_CHARS = 1_000_000
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # per attachment and in total

_LOCALHOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_SECURITIES = frozenset({"starttls", "ssl", "none"})

_ADDRESS_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+"
    r"@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*"
    r"\.[A-Za-z]{2,}$"
)
_CONTENT_TYPE_RE = re.compile(r"^[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+$")

# Attachment inputs accepted by build_message()/send():
#   "path/to/file.pdf" | Path(...)                      -> read from disk
#   {"filename": "a.txt", "content": b"...",
#    "content_type": "text/plain"}                     -> in-memory
#   ("a.txt", b"...") | ("a.txt", b"...", "text/plain") -> in-memory
AttachmentInput = Union[str, Path, Mapping[str, Any], tuple]


class MailConfigError(ValueError):
    """SMTP configuration is missing or invalid.

    The message names environment variables only -- never their values.
    """


def _reject_header_injection(value: str, field_name: str) -> None:
    if any(ch in value for ch in ("\r", "\n", "\0")):
        raise ValueError(f"{field_name} contains CR/LF/NUL (header injection rejected)")


def validate_address(address: Any, field_name: str = "address") -> str:
    """Return the stripped bare address, or raise ``ValueError``.

    Only bare ``local@domain.tld`` is accepted: no display names, no
    angle brackets, no comma/semicolon lists, no whitespace inside.
    """
    if not isinstance(address, str) or not address.strip():
        raise ValueError(f"{field_name} must be a non-empty email address string")
    addr = address.strip()
    _reject_header_injection(addr, field_name)
    if len(addr) > 254 or not _ADDRESS_RE.match(addr):
        raise ValueError(f"{field_name} is not a valid bare email address: {addr!r}")
    local, _, domain = addr.partition("@")
    if local.startswith(".") or local.endswith(".") or ".." in local or ".." in domain:
        raise ValueError(f"{field_name} is not a valid bare email address: {addr!r}")
    return addr


def _validate_recipients(
    to: Union[str, Sequence[str]], cc: Optional[Union[str, Sequence[str]]]
) -> tuple[list[str], list[str]]:
    def as_list(value: Any, name: str) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, Sequence):
            return list(value)
        raise ValueError(f"{name} must be an address string or a list of them")

    to_list = [validate_address(a, "to") for a in as_list(to, "to")]
    cc_list = [validate_address(a, "cc") for a in as_list(cc, "cc")]
    if not to_list:
        raise ValueError("at least one 'to' recipient is required")
    # De-duplicate (case-insensitively), preserving order; a cc that is
    # already a direct recipient is dropped, not double-sent.
    seen: set[str] = set()
    unique_to: list[str] = []
    for addr in to_list:
        if addr.lower() not in seen:
            seen.add(addr.lower())
            unique_to.append(addr)
    unique_cc: list[str] = []
    for addr in cc_list:
        if addr.lower() not in seen:
            seen.add(addr.lower())
            unique_cc.append(addr)
    if len(unique_to) + len(unique_cc) > MAX_RECIPIENTS:
        raise ValueError(f"too many recipients (max {MAX_RECIPIENTS})")
    return unique_to, unique_cc


def _normalize_attachments(
    attachments: Optional[Sequence[AttachmentInput]],
) -> list[tuple[str, bytes, str, str]]:
    """Return [(filename, content, maintype, subtype)], fully validated."""
    if not attachments:
        return []
    normalized: list[tuple[str, bytes, str, str]] = []
    total = 0
    for item in attachments:
        filename: Any
        content: Any
        content_type: Optional[str] = None
        if isinstance(item, (str, Path)):
            path = Path(item)
            if not path.is_file():
                raise ValueError(f"attachment file does not exist: {path}")
            filename = path.name
            content = path.read_bytes()
        elif isinstance(item, Mapping):
            filename = item.get("filename")
            content = item.get("content")
            content_type = item.get("content_type")
        elif isinstance(item, tuple) and len(item) in (2, 3):
            filename, content = item[0], item[1]
            content_type = item[2] if len(item) == 3 else None
        else:
            raise ValueError(
                "attachment must be a path, a {'filename','content'} dict, "
                "or a (filename, bytes) tuple"
            )
        if not isinstance(filename, str) or not filename.strip():
            raise ValueError("attachment filename must be a non-empty string")
        filename = Path(filename.strip()).name  # header carries basename only
        _reject_header_injection(filename, "attachment filename")
        if isinstance(content, str):
            content = content.encode("utf-8")
        if not isinstance(content, (bytes, bytearray)):
            raise ValueError(f"attachment {filename!r} content must be bytes")
        content = bytes(content)
        if len(content) > MAX_ATTACHMENT_BYTES:
            raise ValueError(f"attachment {filename!r} exceeds {MAX_ATTACHMENT_BYTES} bytes")
        total += len(content)
        if total > MAX_ATTACHMENT_BYTES:
            raise ValueError(f"attachments exceed {MAX_ATTACHMENT_BYTES} bytes in total")
        if content_type is None:
            content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        if not isinstance(content_type, str) or not _CONTENT_TYPE_RE.match(content_type):
            raise ValueError(f"attachment {filename!r} has an invalid content_type")
        maintype, _, subtype = content_type.partition("/")
        normalized.append((filename, content, maintype, subtype))
    return normalized


def _validate_subject_body(subject: Any, body: Any) -> tuple[str, str]:
    if not isinstance(subject, str) or not subject.strip():
        raise ValueError("subject must be a non-empty string")
    _reject_header_injection(subject, "subject")
    if len(subject) > MAX_SUBJECT_CHARS:
        raise ValueError(f"subject exceeds {MAX_SUBJECT_CHARS} characters")
    if not isinstance(body, str):
        raise ValueError("body must be a string")
    if len(body) > MAX_BODY_CHARS:
        raise ValueError(f"body exceeds {MAX_BODY_CHARS} characters")
    return subject, body


def build_message(
    *,
    from_addr: str,
    to: Union[str, Sequence[str]],
    subject: str,
    body: str,
    cc: Optional[Union[str, Sequence[str]]] = None,
    attachments: Optional[Sequence[AttachmentInput]] = None,
) -> EmailMessage:
    """Build a validated ``EmailMessage``. Pure: sends nothing.

    Raises ``ValueError`` on an invalid recipient, header injection,
    an oversized/missing attachment, or a bad subject/body.
    """
    sender = validate_address(from_addr, "from")
    to_list, cc_list = _validate_recipients(to, cc)
    subject, body = _validate_subject_body(subject, body)
    files = _normalize_attachments(attachments)

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = ", ".join(to_list)
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.partition("@")[2])
    msg.set_content(body)
    for filename, content, maintype, subtype in files:
        msg.add_attachment(content, maintype=maintype, subtype=subtype, filename=filename)
    return msg


def message_fingerprint(
    *,
    from_addr: str,
    to: Union[str, Sequence[str]],
    subject: str,
    body: str,
    cc: Optional[Union[str, Sequence[str]]] = None,
    attachments: Optional[Sequence[AttachmentInput]] = None,
) -> str:
    """SHA-256 over the exact message content an approver is approving.

    Binds sender, every recipient, subject, body and each attachment's
    name + content hash. Any edit after approval changes the fingerprint
    and invalidates an approval token issued for the earlier version.
    """
    sender = validate_address(from_addr, "from")
    to_list, cc_list = _validate_recipients(to, cc)
    subject, body = _validate_subject_body(subject, body)
    files = _normalize_attachments(attachments)
    canonical = {
        "from": sender.lower(),
        "to": [a.lower() for a in to_list],
        "cc": [a.lower() for a in cc_list],
        "subject": subject,
        "body": body,
        "attachments": [
            {"filename": name, "sha256": hashlib.sha256(content).hexdigest()}
            for name, content, _mt, _st in files
        ],
    }
    blob = json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


@dataclass(frozen=True)
class MailConfig:
    """SMTP settings. ``password`` is never shown in repr/str/errors."""

    host: str
    user: str
    password: str = field(repr=False)
    from_addr: str = ""
    port: int = 587
    security: str = "starttls"  # starttls | ssl | none (localhost only)
    timeout: float = 30.0

    def __post_init__(self) -> None:
        if not isinstance(self.host, str) or not self.host.strip():
            raise MailConfigError("SMTP host is empty")
        _reject_header_injection(self.host, "SMTP host")
        if not isinstance(self.user, str) or not self.user.strip():
            raise MailConfigError("SMTP user is empty")
        if not isinstance(self.password, str) or not self.password:
            raise MailConfigError("SMTP password is empty")
        if not isinstance(self.port, int) or not (1 <= self.port <= 65535):
            raise MailConfigError("SMTP port must be an integer in 1..65535")
        if self.security not in _SECURITIES:
            raise MailConfigError("SMTP security must be 'starttls', 'ssl' or 'none'")
        sender = self.from_addr.strip() if isinstance(self.from_addr, str) else ""
        if not sender:
            # Default sender is the login user when that is an address.
            try:
                sender = validate_address(self.user, "from")
            except ValueError:
                raise MailConfigError(
                    f"no sender address: set {ENV_FROM} (SMTP user is not an address)"
                ) from None
        else:
            try:
                sender = validate_address(sender, "from")
            except ValueError as exc:
                raise MailConfigError(str(exc)) from None
        object.__setattr__(self, "host", self.host.strip())
        object.__setattr__(self, "user", self.user.strip())
        object.__setattr__(self, "from_addr", sender)

    def __repr__(self) -> str:  # password deliberately absent
        return (
            f"MailConfig(host={self.host!r}, port={self.port}, user={self.user!r}, "
            f"from_addr={self.from_addr!r}, security={self.security!r}, "
            f"password='***REDACTED***')"
        )

    __str__ = __repr__

    @classmethod
    def from_env(cls, environ: Optional[Mapping[str, str]] = None) -> "MailConfig":
        """Build config from the environment or raise ``MailConfigError``.

        The error lists the *names* of missing variables only.
        """
        env = os.environ if environ is None else environ
        missing = [name for name in (ENV_HOST, ENV_USER, ENV_PASSWORD)
                   if not (env.get(name) or "").strip()]
        if missing:
            raise MailConfigError(
                "SMTP config missing from environment: " + ", ".join(missing)
            )
        port_raw = (env.get(ENV_PORT) or "").strip()
        security = (env.get(ENV_SECURITY) or "").strip().lower()
        if not security:
            security = "ssl" if port_raw == "465" else "starttls"
        if security not in _SECURITIES:
            raise MailConfigError(f"{ENV_SECURITY} must be 'starttls', 'ssl' or 'none'")
        if port_raw:
            try:
                port = int(port_raw)
            except ValueError:
                raise MailConfigError(f"{ENV_PORT} must be an integer") from None
        else:
            port = 465 if security == "ssl" else 587
        return cls(
            host=env[ENV_HOST].strip(),
            user=env[ENV_USER].strip(),
            password=env[ENV_PASSWORD],
            from_addr=(env.get(ENV_FROM) or "").strip(),
            port=port,
            security=security,
        )


class MailTransport:
    """Approval-gated SMTP sender. Dry-run unless told otherwise, in writing.

    Parameters
    ----------
    config:
        A :class:`MailConfig`. If ``None``, config is read from
        ``environ`` (default ``os.environ``) at real-send time.
    environ:
        Environment mapping for config / approval secret (tests inject a
        dict; production leaves it ``None``).
    approve_fn:
        The core's human gate: called with the exact ``mail_send``
        action dict; the send proceeds only if it returns exactly
        ``True``. When set, it is the only approval path -- a token
        cannot override a human "no".
    smtp_factory:
        ``factory(host, port, timeout=...)`` returning an SMTP-like
        object (``starttls``/``login``/``send_message``/``quit``).
        Tests inject a fake; production uses :mod:`smtplib`.
    policy:
        Policy engine instance; defaults to ``PolicyEngine()``.
    """

    def __init__(
        self,
        config: Optional[MailConfig] = None,
        *,
        environ: Optional[Mapping[str, str]] = None,
        approve_fn: Optional[Callable[[dict], Any]] = None,
        smtp_factory: Optional[Callable[..., Any]] = None,
        policy: Optional[PolicyEngine] = None,
    ) -> None:
        self._config = config
        self._environ = environ
        self._approve_fn = approve_fn
        self._smtp_factory = smtp_factory
        self._policy = policy if policy is not None else PolicyEngine()

    # -- approval token (human-gate side) --------------------------------

    def issue_approval_token(self, **message_fields: Any) -> str:
        """Mint an approval token for one exact message.

        Call this ONLY after a human has approved the exact recipient,
        subject, body and attachments (the core/UI side of the gate).
        If the same automatic code path both issues and spends the
        token, the gate means nothing -- that wiring is the caller's
        responsibility, and this docstring is the warning label.

        Requires ``SARIX_MAIL_APPROVAL_SECRET`` in the environment; the
        secret itself is never returned or printed.
        """
        secret = self._approval_secret()
        if not secret:
            raise MailConfigError(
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

    # -- sending ----------------------------------------------------------

    def send(
        self,
        *,
        to: Union[str, Sequence[str]],
        subject: str,
        body: str,
        cc: Optional[Union[str, Sequence[str]]] = None,
        attachments: Optional[Sequence[AttachmentInput]] = None,
        from_addr: Optional[str] = None,
        approval_token: Optional[str] = None,
        dry_run: bool = True,
    ) -> dict:
        """Send one mail, or (by default) only build and validate it.

        Returns a result dict; expected failures (bad recipient, missing
        config, missing approval, SMTP refusal) come back as
        ``{"ok": False, "sent": False, "error": ...}`` -- never as a
        fake success, and never containing a password or token.
        """
        # Resolve a sender for building/fingerprinting. A dry run without
        # any config uses a clearly-labelled placeholder; a real send
        # re-resolves against config below and refuses placeholders.
        config: Optional[MailConfig] = self._config
        config_error: Optional[str] = None
        if config is None:
            try:
                config = MailConfig.from_env(self._environ)
            except MailConfigError as exc:
                config_error = str(exc)

        sender = from_addr or (config.from_addr if config else None)
        placeholder_sender = sender is None
        if placeholder_sender:
            sender = "sarix-dry-run@example.invalid"

        result: dict[str, Any] = {
            "ok": False,
            "sent": False,
            "dry_run": dry_run is not False,
            "partial": False,
            "to": [],
            "cc": [],
            "subject": subject if isinstance(subject, str) else "",
            "message_id": None,
            "fingerprint": None,
            "refused": [],
            "error": None,
            "detail": "",
        }

        # Validate + build first: no gate, config or network work happens
        # for a message that is not even well-formed.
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

        result.update(
            to=to_list, cc=cc_list,
            message_id=msg["Message-ID"], fingerprint=fingerprint,
        )

        # Gate 3: dry-run default. Only the literal False goes further.
        if dry_run is not False:
            result["ok"] = True
            result["detail"] = (
                "dry-run: message built and validated, NOT sent"
                + (" (placeholder sender; no SMTP config)" if placeholder_sender else "")
            )
            return result

        # Gate 1: config must exist in the environment.
        if config is None:
            result["error"] = config_error or "SMTP config missing from environment"
            result["detail"] = "real send refused: no SMTP config; nothing sent"
            return result
        if placeholder_sender or sender.lower() != config.from_addr.lower():
            result["error"] = (
                "from_addr must be the configured sender "
                f"({config.from_addr}); spoofing another identity is refused"
            )
            result["detail"] = "real send refused: sender mismatch; nothing sent"
            return result

        # Policy: mail_send must classify T2 / needs-approval. Anything
        # else (a changed policy, a blocked tier) fails closed.
        action = {
            "kind": "mail_send",
            "params": {
                "from": sender, "to": to_list, "cc": cc_list,
                "subject": subject, "body": body,
                "attachments": [name for name, _c, _m, _s
                                in _normalize_attachments(attachments)],
                "fingerprint": fingerprint,
            },
            "description": f"send mail to {', '.join(to_list)}: {subject}",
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

        # All three gates passed: talk SMTP.
        return self._deliver(config, msg, to_list, cc_list, result, approval_token)

    # -- SMTP delivery ------------------------------------------------------

    def _deliver(
        self,
        config: MailConfig,
        msg: EmailMessage,
        to_list: list[str],
        cc_list: list[str],
        result: dict,
        approval_token: Optional[str],
    ) -> dict:
        if config.security == "none" and config.host.lower() not in _LOCALHOSTS:
            result["error"] = (
                "security='none' refused for a non-localhost SMTP host "
                "(password would cross the network in plaintext); nothing sent"
            )
            return result

        smtp = None
        try:
            smtp = self._connect(config)
            if config.security == "starttls":
                # No plaintext fallback: if STARTTLS fails, we stop here.
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
            smtp.login(config.user, config.password)
            refused = smtp.send_message(msg, to_addrs=to_list + cc_list) or {}
        except Exception as exc:
            result["error"] = self._sanitize(
                f"SMTP send failed ({type(exc).__name__}): {exc}",
                config, approval_token)
            result["detail"] = "SMTP delivery failed; message not sent"
            return result
        finally:
            if smtp is not None:
                try:
                    smtp.quit()
                except Exception:
                    try:
                        smtp.close()
                    except Exception:
                        pass

        if refused:
            refused_addrs = sorted(str(a) for a in refused)
            result["refused"] = refused_addrs
            result["partial"] = len(refused_addrs) < len(to_list) + len(cc_list)
            result["error"] = (
                "SMTP server refused recipient(s): " + ", ".join(refused_addrs)
            )
            result["detail"] = (
                "partial delivery: some recipients accepted, some refused"
                if result["partial"] else "no recipient accepted the message"
            )
            return result

        result["ok"] = True
        result["sent"] = True
        result["detail"] = (
            f"sent via {config.host}:{config.port} to "
            f"{', '.join(to_list + cc_list)}"
        )
        return result

    def _connect(self, config: MailConfig) -> Any:
        if self._smtp_factory is not None:
            return self._smtp_factory(config.host, config.port, timeout=config.timeout)
        if config.security == "ssl":
            return smtplib.SMTP_SSL(
                config.host, config.port, timeout=config.timeout,
                context=ssl.create_default_context(),
            )
        return smtplib.SMTP(config.host, config.port, timeout=config.timeout)

    def _sanitize(
        self,
        text: str,
        config: Optional[MailConfig],
        approval_token: Optional[str],
    ) -> str:
        """Strip exact secret values, then apply policy secret-masking."""
        secrets = [self._approval_secret(), approval_token or ""]
        if config is not None:
            secrets.append(config.password)
        for secret in secrets:
            if secret:
                text = text.replace(secret, "***REDACTED***")
        return mask_secrets(text)
