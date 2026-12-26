"""Sarix capability tokens: signed, time-bound, scope-bound, single-use.

A capability token is proof that a human (or a trusted part of Sarix
acting for one) approved *one specific kind of action* on *one specific
target pattern* for a *short time*. The executor side must not run a
guarded action at all unless it is handed a token that verifies --
"no token, no action" is enforced by :meth:`CapabilityGate.run_guarded`,
which calls the action callable only after verification succeeds.

Token format (three dot-separated segments)::

    v1.<base64url(payload-json)>.<base64url(signature)>

    payload   = {"v": 1, "kind": <action kind>, "target": <pattern>,
                 "iat": <issued-at, epoch seconds>,
                 "exp": <expiry, epoch seconds>,
                 "nonce": <128-bit random, base64url>,
                 "sub": <optional subject>}
    signature = HMAC-SHA256(secret, b"sarix-capability/v1\\x00" + payload-segment)

The domain prefix keeps these signatures unusable in any other Sarix
HMAC construction and vice versa. Verification recomputes the HMAC and
compares with ``hmac.compare_digest`` (constant-time) *before* any
claim in the payload is trusted.

Scope
-----
``kind`` must match exactly (normalised to lower case), e.g.
``file_delete``. ``target`` is a glob-style pattern matched against the
concrete target of the attempted action:

* ``*``  matches any run of characters *within* one path segment
  (it does not cross ``/``),
* ``**`` matches across ``/`` as well,
* ``?``  matches one character other than ``/``,
* ``[...]`` is a character class (``[!...]`` negates), never matching ``/``.

So ``/home/user/docs/*.txt`` authorises ``/home/user/docs/a.txt`` but
not ``/home/user/docs/sub/a.txt``; ``/home/user/docs/**`` authorises
both. A bare ``*``/``**`` pattern authorises every target of that kind:
possible, but the issuer should prefer the narrowest pattern that fits
(least privilege).

Time bound
----------
Tokens live at most :data:`MAX_TTL_SECONDS` (1 hour; default 5 minutes).
A token is rejected once ``now >= exp``, and also if its ``iat`` is
more than :data:`CLOCK_LEEWAY_SECONDS` in the future.

Replay rok (single use)
-----------------------
Every token carries a fresh 128-bit random nonce. A successful
verification *consumes* the nonce: presenting the same token again --
even inside its validity window, even for the same in-scope action --
raises :class:`CapabilityReplayError`. A failed verification (wrong
scope, expired, tampered) does not consume the nonce, so one mistaken
attempt does not burn a legitimate token.

Seema / limits, stated plainly: the consumed-nonce store is in memory
in this process. Restarting the process forgets it, so a still-unexpired
token could be replayed once after a restart, and two processes do not
share replay state. The short maximum lifetime bounds that window;
a deployment that needs cross-process replay protection must put a
shared store behind this gate (future work, not claimed here).

Secret
------
The signing secret comes from the ``SARIX_CAPABILITY_SECRET``
environment variable (or an explicit constructor argument, for tests
and embedding). It must be at least 32 bytes -- generate one with
``python3 -c "import secrets; print(secrets.token_hex(32))"`` and put
it in the environment, never in code or in a file in the repo. If no
secret is available the gate refuses to be constructed (fail closed);
there is no built-in fallback secret. The secret is never printed,
logged, returned, or included in ``repr`` or exception messages, and
neither is any token.

Python 3.12, standard library only.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from typing import Any, Callable

__all__ = [
    "SECRET_ENV_VAR",
    "DEFAULT_TTL_SECONDS",
    "MAX_TTL_SECONDS",
    "CLOCK_LEEWAY_SECONDS",
    "CapabilityError",
    "CapabilityMissingError",
    "CapabilitySignatureError",
    "CapabilityExpiredError",
    "CapabilityScopeError",
    "CapabilityReplayError",
    "CapabilityGate",
    "issue_token",
    "verify_token",
    "require_capability",
    "run_guarded",
]

SECRET_ENV_VAR = "SARIX_CAPABILITY_SECRET"
DEFAULT_TTL_SECONDS = 300          # 5 minutes
MAX_TTL_SECONDS = 3600             # hard cap: capabilities are short-lived
CLOCK_LEEWAY_SECONDS = 30          # tolerated iat-in-the-future skew
_MIN_SECRET_BYTES = 32
_NONCE_BYTES = 16                  # 128-bit random nonce per token
_SIGNATURE_BYTES = 32              # HMAC-SHA256 output
_MAX_KIND_CHARS = 64
_MAX_TARGET_CHARS = 1024
_MAX_SUBJECT_CHARS = 128
_VERSION = 1
_DOMAIN = b"sarix-capability/v1\x00"
_KIND_RE = re.compile(r"^[a-z0-9][a-z0-9_.:-]*$")


# ---------------------------------------------------------------------------
# Errors. Messages never contain the secret or the token.
# ---------------------------------------------------------------------------

class CapabilityError(Exception):
    """Base error for every capability failure (fail closed)."""


class CapabilityMissingError(CapabilityError):
    """No token was presented at all. The action must not run."""


class CapabilitySignatureError(CapabilityError):
    """Malformed token, bad signature, or wrong secret.

    Deliberately one error for all three: an attacker probing the gate
    learns nothing about which check failed.
    """


class CapabilityExpiredError(CapabilityError):
    """Token is expired, or not yet valid (iat too far in the future)."""


class CapabilityScopeError(CapabilityError):
    """Token is genuine but does not cover this kind/target."""


class CapabilityReplayError(CapabilityError):
    """Token was already consumed. Capabilities are single-use."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    if not segment or not re.fullmatch(r"[A-Za-z0-9_-]+", segment):
        raise CapabilitySignatureError("malformed capability token")
    padded = segment + "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise CapabilitySignatureError("malformed capability token") from None


def _normalise_kind(kind: Any) -> str:
    if not isinstance(kind, str):
        raise CapabilityError("action kind must be a string")
    kind = kind.strip().lower()
    if not kind or len(kind) > _MAX_KIND_CHARS or not _KIND_RE.match(kind):
        raise CapabilityError(
            "action kind must be 1-64 chars of [a-z0-9_.:-], "
            "starting with a letter or digit")
    return kind


def _check_target_text(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CapabilityError(f"{what} must be a non-empty string")
    if len(value) > _MAX_TARGET_CHARS or "\x00" in value or "\n" in value:
        raise CapabilityError(f"{what} is too long or contains control characters")
    return value


def _pattern_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate the target glob (see module docstring) to a regex.

    ``*`` stays inside one path segment, ``**`` crosses ``/``; every
    other character is literal except ``?`` and ``[...]`` classes.
    """
    out: list[str] = []
    i, n = 0, len(pattern)
    while i < n:
        char = pattern[i]
        if char == "*":
            if pattern.startswith("**", i):
                out.append(".*")
                i += 2
                # "**/" also matches zero directories: "a/**/b" ~ "a/b".
                if i < n and pattern[i] == "/":
                    out.append("/?")
                    i += 1
            else:
                out.append("[^/]*")
                i += 1
        elif char == "?":
            out.append("[^/]")
            i += 1
        elif char == "[":
            # Character class: [!...] negates; a ']' right after '[' or
            # '[!' is a literal member. Unterminated '[' is literal.
            j = i + 1
            if j < n and pattern[j] in "!^":
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:
                out.append(re.escape(char))
                i += 1
            else:
                body = pattern[i + 1:j]
                if body.startswith("!"):
                    body = "^" + body[1:]
                body = body.replace("\\", "\\\\")
                # A class must never match the path separator.
                if body.startswith("^"):
                    body = "^/" + body[1:]
                else:
                    out.append("(?!/)")
                out.append(f"[{body}]")
                i = j + 1
        else:
            out.append(re.escape(char))
            i += 1
    return re.compile("(?s:" + "".join(out) + r")\Z")


def _target_matches(pattern: str, target: str) -> bool:
    return _pattern_to_regex(pattern).match(target) is not None


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------

class CapabilityGate:
    """Issues and verifies capability tokens; guards action execution.

    One gate instance holds the secret and the consumed-nonce store, so
    the same instance (or the module-level functions, which share one)
    must verify a token for replay protection to apply.

    ``secret``: explicit secret (``str``/``bytes``, >= 32 bytes). When
    omitted it is read from the ``SARIX_CAPABILITY_SECRET`` environment
    variable; if that is unset/empty/too short, construction raises
    :class:`CapabilityError` -- fail closed, no fallback secret.

    ``clock``: zero-argument callable returning epoch seconds
    (injectable for tests; defaults to ``time.time``).
    """

    def __init__(self, secret: str | bytes | None = None, *,
                 clock: Callable[[], float] = time.time) -> None:
        if secret is None:
            secret = os.environ.get(SECRET_ENV_VAR)
            if not secret:
                raise CapabilityError(
                    f"no capability secret: set the {SECRET_ENV_VAR} "
                    "environment variable (32+ random bytes); "
                    "refusing to run without one")
        if isinstance(secret, str):
            raw = secret.encode("utf-8")
        elif isinstance(secret, (bytes, bytearray)):
            raw = bytes(secret)
        else:
            raise CapabilityError("capability secret must be str or bytes")
        if len(raw) < _MIN_SECRET_BYTES:
            raise CapabilityError(
                f"capability secret too short (minimum {_MIN_SECRET_BYTES} "
                "bytes); use a long random secret")
        self._secret = raw
        self._clock = clock
        self._lock = threading.Lock()
        self._consumed: dict[str, int] = {}   # nonce -> token expiry

    def __repr__(self) -> str:  # never includes the secret
        return f"CapabilityGate(consumed_nonces={len(self._consumed)})"

    # -- issuing ----------------------------------------------------------

    def issue(self, action_kind: str, target_pattern: str, *,
              ttl_seconds: int = DEFAULT_TTL_SECONDS,
              subject: str | None = None,
              now: float | None = None) -> str:
        """Mint a single-use token for one kind + target pattern.

        ``ttl_seconds`` must be 1..MAX_TTL_SECONDS. ``subject`` optionally
        records who/what the capability was granted to (informational;
        it is signed, so it cannot be forged, but scope checks do not
        use it). Returns the token string -- treat it like a password
        until it is used or expires.
        """
        kind = _normalise_kind(action_kind)
        pattern = _check_target_text(target_pattern, "target pattern")
        if (not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool)
                or not (1 <= ttl_seconds <= MAX_TTL_SECONDS)):
            raise CapabilityError(
                f"ttl_seconds must be an int in 1..{MAX_TTL_SECONDS}")
        if subject is not None and (
                not isinstance(subject, str)
                or len(subject) > _MAX_SUBJECT_CHARS):
            raise CapabilityError(
                f"subject must be a string of at most {_MAX_SUBJECT_CHARS} chars")
        issued_at = int(self._clock() if now is None else now)
        payload: dict[str, Any] = {
            "v": _VERSION,
            "kind": kind,
            "target": pattern,
            "iat": issued_at,
            "exp": issued_at + ttl_seconds,
            "nonce": _b64url_encode(secrets.token_bytes(_NONCE_BYTES)),
        }
        if subject is not None:
            payload["sub"] = subject
        payload_segment = _b64url_encode(json.dumps(
            payload, sort_keys=True, separators=(",", ":"),
            ensure_ascii=False).encode("utf-8"))
        signature = self._sign(payload_segment)
        return f"v{_VERSION}.{payload_segment}.{_b64url_encode(signature)}"

    def _sign(self, payload_segment: str) -> bytes:
        return hmac.new(self._secret,
                        _DOMAIN + payload_segment.encode("ascii"),
                        hashlib.sha256).digest()

    # -- verifying --------------------------------------------------------

    def verify(self, token: str | None, action_kind: str, target: str, *,
               now: float | None = None, consume: bool = True) -> dict:
        """Verify *token* authorises ``action_kind`` on ``target``.

        Returns the verified claims dict on success; raises a
        :class:`CapabilityError` subclass on any failure. With the
        default ``consume=True`` a successful verification burns the
        nonce, so the same token can never verify again (replay rok).
        ``consume=False`` is a peek for diagnostics/UI ("would this
        work?") -- it must never be the check that lets an action run;
        use :meth:`require` or :meth:`run_guarded` for that.
        """
        if token is None or (isinstance(token, str) and not token.strip()):
            raise CapabilityMissingError(
                "no capability token presented; action not authorised")
        if not isinstance(token, str):
            raise CapabilitySignatureError("malformed capability token")
        kind = _normalise_kind(action_kind)
        target = _check_target_text(target, "target")
        moment = self._clock() if now is None else now

        parts = token.strip().split(".")
        if len(parts) != 3 or parts[0] != f"v{_VERSION}":
            raise CapabilitySignatureError("malformed capability token")
        payload_segment, signature_segment = parts[1], parts[2]
        signature = _b64url_decode(signature_segment)
        if len(signature) != _SIGNATURE_BYTES:
            raise CapabilitySignatureError("malformed capability token")
        # Constant-time compare, BEFORE trusting anything in the payload.
        if not hmac.compare_digest(self._sign(payload_segment), signature):
            raise CapabilitySignatureError(
                "capability signature mismatch (tampered token or wrong secret)")

        claims = self._parse_claims(_b64url_decode(payload_segment))

        if claims["iat"] > moment + CLOCK_LEEWAY_SECONDS:
            raise CapabilityExpiredError("capability token is not yet valid")
        if moment >= claims["exp"]:
            raise CapabilityExpiredError("capability token has expired")
        if claims["kind"] != kind:
            raise CapabilityScopeError(
                f"capability covers kind {claims['kind']!r}, not {kind!r}")
        if not _target_matches(claims["target"], target):
            raise CapabilityScopeError(
                "capability target pattern does not cover this target")

        if consume:
            with self._lock:
                self._prune_locked(moment)
                if claims["nonce"] in self._consumed:
                    raise CapabilityReplayError(
                        "capability token already used; "
                        "capabilities are single-use")
                self._consumed[claims["nonce"]] = claims["exp"]
        return dict(claims)

    @staticmethod
    def _parse_claims(raw: bytes) -> dict:
        """Validate claim shapes. Only called after the signature passed,
        but a genuine signer bug must still fail closed, not crash open."""
        try:
            claims = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise CapabilitySignatureError("malformed capability token") from None
        if not isinstance(claims, dict) or claims.get("v") != _VERSION:
            raise CapabilitySignatureError("malformed capability token")
        kind, target = claims.get("kind"), claims.get("target")
        iat, exp, nonce = claims.get("iat"), claims.get("exp"), claims.get("nonce")
        if (
            not isinstance(kind, str) or not _KIND_RE.match(kind)
            or not isinstance(target, str) or not target
            or len(target) > _MAX_TARGET_CHARS
            or not isinstance(iat, int) or isinstance(iat, bool)
            or not isinstance(exp, int) or isinstance(exp, bool)
            or exp <= iat or exp - iat > MAX_TTL_SECONDS
            or not isinstance(nonce, str)
            or len(_b64url_decode(nonce)) != _NONCE_BYTES
            or ("sub" in claims and not isinstance(claims["sub"], str))
        ):
            raise CapabilitySignatureError("malformed capability token")
        return claims

    def _prune_locked(self, moment: float) -> None:
        """Forget consumed nonces whose tokens have expired anyway."""
        expired = [n for n, exp in self._consumed.items() if moment >= exp]
        for nonce in expired:
            del self._consumed[nonce]

    # -- the gate: bina token, action impossible ---------------------------

    def require(self, token: str | None, action_kind: str, target: str, *,
                now: float | None = None) -> dict:
        """The gate check: verify + consume, or raise. Returns claims.

        Call this immediately before performing a guarded action; if it
        raises, the action must not run. Prefer :meth:`run_guarded`,
        which makes running the action without a valid token impossible
        by construction rather than by caller discipline.
        """
        return self.verify(token, action_kind, target, now=now, consume=True)

    def run_guarded(self, token: str | None, action_kind: str, target: str,
                    action: Callable[..., Any], *args: Any,
                    now: float | None = None, **kwargs: Any) -> Any:
        """Run ``action(*args, **kwargs)`` only if *token* authorises it.

        Missing/invalid/expired/out-of-scope/replayed token: raises
        before ``action`` is called -- the callable is never invoked.
        The nonce is consumed before the action runs, so if the action
        itself raises, the token is still burned (fail closed; issue a
        fresh capability to retry). Returns the action's result.
        """
        if not callable(action):
            raise CapabilityError("guarded action must be callable")
        self.require(token, action_kind, target, now=now)
        return action(*args, **kwargs)


# ---------------------------------------------------------------------------
# Module-level convenience API (secret from the environment)
#
# These share one lazily-created gate so replay protection holds across
# calls in this process. If the environment secret changes (rotation),
# a fresh gate replaces the old one and old tokens stop verifying.
# ---------------------------------------------------------------------------

_default_gate: CapabilityGate | None = None
_default_gate_lock = threading.Lock()


def _gate_from_env() -> CapabilityGate:
    global _default_gate
    secret = os.environ.get(SECRET_ENV_VAR)
    if not secret:
        raise CapabilityError(
            f"no capability secret: set the {SECRET_ENV_VAR} "
            "environment variable (32+ random bytes); "
            "refusing to run without one")
    with _default_gate_lock:
        if (_default_gate is None
                or not hmac.compare_digest(
                    _default_gate._secret, secret.encode("utf-8"))):
            _default_gate = CapabilityGate(secret)
        return _default_gate


def issue_token(action_kind: str, target_pattern: str, *,
                ttl_seconds: int = DEFAULT_TTL_SECONDS,
                subject: str | None = None) -> str:
    """Issue a token using the secret from the environment."""
    return _gate_from_env().issue(action_kind, target_pattern,
                                  ttl_seconds=ttl_seconds, subject=subject)


def verify_token(token: str | None, action_kind: str, target: str, *,
                 consume: bool = True) -> dict:
    """Verify (and by default consume) a token; secret from environment."""
    return _gate_from_env().verify(token, action_kind, target, consume=consume)


def require_capability(token: str | None, action_kind: str,
                       target: str) -> dict:
    """Gate check using the environment secret: verify + consume or raise."""
    return _gate_from_env().require(token, action_kind, target)


def run_guarded(token: str | None, action_kind: str, target: str,
                action: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run *action* only with a valid token; secret from environment.

    Without a valid capability the callable is never invoked.
    """
    return _gate_from_env().run_guarded(token, action_kind, target,
                                        action, *args, **kwargs)
