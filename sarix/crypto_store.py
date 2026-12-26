"""Sarix encrypted key-value store + audit external anchor (Wave 2, Lane 6).

CRYPTO SEEMA / LIMITS -- sach, jhooth nahi (read this before trusting it):

* This is **NOT AES** and **NOT SQLCipher**. Python's standard library ships
  no AES, no ChaCha20 and no SQLCipher, so this module builds an
  authenticated-encryption construction out of the primitives stdlib *does*
  provide:

      key derivation : PBKDF2-HMAC-SHA256 (``hashlib.pbkdf2_hmac``,
                       600,000 iterations by default, 16-byte random salt)
      subkeys        : separate encryption / MAC keys via HMAC-SHA256
                       domain separation from the PBKDF2 output
      encryption     : HMAC-SHA256 in counter mode as a keystream
                       (block i = HMAC(enc_key, nonce || i)), XORed with
                       the plaintext; fresh random 16-byte nonce per save
      authentication : encrypt-then-MAC -- HMAC-SHA256(mac_key,
                       domain || canonical header || ciphertext), verified
                       with ``hmac.compare_digest`` *before* decrypting

  HMAC-as-PRF counter mode + encrypt-then-MAC is sound in theory *if* a
  nonce is never reused under the same key (random 128-bit nonces make
  reuse negligible) and the implementation is correct. It is still a
  **custom construction, not a vetted/audited AEAD** (no AES-GCM, no
  ChaCha20-Poly1305). Treat it as a Wave 2 stopgap. **Wave 3 replaces
  this with SQLCipher / a real AEAD library**; do not market this module
  as "AES encryption" or "bank-grade".

* Passphrase entropy is the ceiling. PBKDF2 is not memory-hard (unlike
  scrypt/Argon2): if the store file is stolen, a weak passphrase can be
  brute-forced offline, just slower. Use a long random passphrase
  (``create_key_file`` generates one).
* No forward secrecy: whoever gets the passphrase/key file can decrypt
  every past and future version of the store. Key compromise = total.
* Rollback is NOT detected: an attacker can replace the store file with
  an older valid copy (or delete it) and this module cannot tell. There
  is no external anchor for the store itself.
* While the store is open, plaintext and derived keys live in process
  memory. Python cannot guarantee memory zeroisation, and this module
  makes no side-channel resistance claims.
* The whole key-value map is encrypted as one blob, so key *names* are
  hidden too -- but file size still leaks the approximate total size,
  and file existence / access timing are visible.
* Single writer: one process should own a store file. Concurrent
  writers can overwrite each other's changes (last save wins).
* This module does NOT encrypt ``sarix/memory.py``'s SQLite database --
  that remains plain SQLite with 0o600 permissions until Wave 3
  SQLCipher. This is a separate encrypted KV file.

Key handling:
* Passphrase sources, in order: explicit ``passphrase=`` argument,
  environment variable (default ``SARIX_STORE_PASSPHRASE``), or a key
  file (``key_file=``) that must have 0o600 permissions -- a key file
  readable by group/other is refused.
* The passphrase and derived keys are never printed, logged, returned,
  or included in ``repr`` / exception messages.
* Env vars are visible to child processes and (same-user) ``/proc``;
  a 0o600 key file outside the repo is usually the better option.
  Neither protects against malware running as the same user.

Audit external anchor:
``export_audit_anchor`` snapshots the audit chain head
``{timestamp, count, head}`` as JSON meant to be stored *outside* the
machine / outside the attacker's reach (another device, a git commit,
a printed note...). ``verify_audit_anchor`` then checks that the log
still contains that exact head at that exact position, even if more
entries were appended since. This closes the Wave 1 gap where someone
who can rewrite the whole log could recompute a self-consistent chain.

Anchor seema: the anchor is **unsigned** -- its timestamp is just the
exporter's claim, and its trust comes entirely from where you keep it.
If an attacker can rewrite both the log *and* the anchor, nothing here
detects it. Anchoring only proves "the log has not been rewritten or
truncated since the anchor was taken", nothing more.

Python 3.12, standard library only.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import os
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:  # package import (normal) / direct module import (fallback)
    from .audit import GENESIS_HASH, AuditLog
except ImportError:  # pragma: no cover
    from audit import GENESIS_HASH, AuditLog  # type: ignore

__all__ = [
    "CryptoStore",
    "CryptoStoreError",
    "AuthenticationError",
    "KeyNotConfiguredError",
    "KeyFilePermissionError",
    "create_key_file",
    "export_audit_anchor",
    "verify_audit_anchor",
    "DEFAULT_ENV_VAR",
    "DEFAULT_ITERATIONS",
]

DEFAULT_ENV_VAR = "SARIX_STORE_PASSPHRASE"
DEFAULT_ITERATIONS = 600_000  # OWASP recommendation for PBKDF2-HMAC-SHA256
_MAX_ITERATIONS = 5_000_000  # header cap: a tampered huge value must not DoS open()
_SALT_BYTES = 16
_NONCE_BYTES = 16
_MAC_BYTES = 32
_MIN_PASSPHRASE_BYTES = 12
_FORMAT = "sarix-crypto-store"
_VERSION = 1
_ANCHOR_FORMAT = "sarix-audit-anchor"
_DOMAIN = b"sarix-crypto-store/v1\x00"


class CryptoStoreError(Exception):
    """Base error for this module. Messages never contain key material."""


class AuthenticationError(CryptoStoreError):
    """Wrong passphrase OR tampered/corrupt store -- deliberately the
    same error, so an attacker cannot tell which one it was."""


class KeyNotConfiguredError(CryptoStoreError):
    """No passphrase from argument, environment, or key file."""


class KeyFilePermissionError(CryptoStoreError):
    """Key file is readable by group/other; refused."""


# --------------------------------------------------------------------------
# Key handling (key kabhi print/log nahi hota)
# --------------------------------------------------------------------------

def _resolve_passphrase(
    passphrase: str | bytes | None,
    env_var: str | None,
    key_file: str | os.PathLike | None,
) -> bytes:
    if passphrase is not None:
        raw = passphrase.encode("utf-8") if isinstance(passphrase, str) else bytes(passphrase)
    elif env_var and os.environ.get(env_var):
        raw = os.environ[env_var].encode("utf-8")
    elif key_file is not None:
        path = Path(key_file)
        if not path.exists():
            raise KeyNotConfiguredError(f"key file does not exist: {path}")
        if os.name == "posix" and (path.stat().st_mode & 0o077):
            raise KeyFilePermissionError(
                f"key file {path} is group/other-accessible; chmod 600 it first"
            )
        raw = path.read_bytes().strip()
    else:
        raise KeyNotConfiguredError(
            "no passphrase: pass passphrase=, set "
            f"${env_var or DEFAULT_ENV_VAR}, or pass key_file= (0o600)"
        )
    if len(raw) < _MIN_PASSPHRASE_BYTES:
        raise CryptoStoreError(
            f"passphrase too short (minimum {_MIN_PASSPHRASE_BYTES} bytes); "
            "use a long random passphrase, e.g. via create_key_file()"
        )
    return raw


def create_key_file(path: str | os.PathLike) -> Path:
    """Create a new 0o600 key file with a random passphrase. Returns the path.

    The generated key itself is never returned, printed or logged.
    Refuses to overwrite an existing file (that would orphan any store
    encrypted with the old key).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, (secrets.token_urlsafe(32) + "\n").encode("ascii"))
        os.fsync(fd)
    finally:
        os.close(fd)
    return path


# --------------------------------------------------------------------------
# Primitives: PBKDF2 -> subkeys -> HMAC-CTR stream, encrypt-then-MAC
# --------------------------------------------------------------------------

def _derive_keys(passphrase: bytes, salt: bytes, iterations: int) -> tuple[bytes, bytes]:
    master = hashlib.pbkdf2_hmac("sha256", passphrase, salt, iterations, dklen=32)
    enc_key = hmac.new(master, b"sarix-crypto-store/v1/enc", hashlib.sha256).digest()
    mac_key = hmac.new(master, b"sarix-crypto-store/v1/mac", hashlib.sha256).digest()
    del master
    return enc_key, mac_key


def _keystream_xor(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 0
    offset = 0
    while offset < len(data):
        block = hmac.new(
            enc_key, nonce + counter.to_bytes(8, "big"), hashlib.sha256
        ).digest()
        chunk = data[offset:offset + len(block)]
        for i, byte in enumerate(chunk):
            out[offset + i] = byte ^ block[i]
        offset += len(chunk)
        counter += 1
    return bytes(out)


def _canonical(obj: Any) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _b64encode(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64decode(text: Any) -> bytes:
    if not isinstance(text, str):
        raise AuthenticationError("store is corrupt or tampered")
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError):
        raise AuthenticationError("store is corrupt or tampered") from None


def _seal(enc_key: bytes, mac_key: bytes, salt: bytes, iterations: int,
          plaintext: bytes) -> dict:
    nonce = secrets.token_bytes(_NONCE_BYTES)  # fresh nonce, every save
    header = {
        "format": _FORMAT,
        "version": _VERSION,
        "kdf": {
            "name": "PBKDF2-HMAC-SHA256",
            "iterations": iterations,
            "salt": _b64encode(salt),
        },
        "cipher": {
            "name": "HMAC-SHA256-CTR+encrypt-then-MAC (NOT AES)",
            "nonce": _b64encode(nonce),
        },
    }
    ciphertext = _keystream_xor(enc_key, nonce, plaintext)
    mac = hmac.new(
        mac_key, _DOMAIN + _canonical(header) + b"\x00" + ciphertext,
        hashlib.sha256,
    ).digest()
    return {**header, "ciphertext": _b64encode(ciphertext), "mac": _b64encode(mac)}


def _open_envelope(
    passphrase: bytes, envelope: Any
) -> tuple[bytes, bytes, int, bytes, bytes]:
    """Verify MAC, then decrypt.

    Returns (enc_key, mac_key, iterations, salt, plaintext)."""
    if not isinstance(envelope, dict):
        raise AuthenticationError("store is corrupt or tampered")
    try:
        header = {
            "format": envelope["format"],
            "version": envelope["version"],
            "kdf": envelope["kdf"],
            "cipher": envelope["cipher"],
        }
        kdf, cipher = header["kdf"], header["cipher"]
        iterations = kdf["iterations"]
        salt = _b64decode(kdf["salt"])
        nonce = _b64decode(cipher["nonce"])
        ciphertext = _b64decode(envelope["ciphertext"])
        mac = _b64decode(envelope["mac"])
    except (KeyError, TypeError):
        raise AuthenticationError("store is corrupt or tampered") from None
    if (
        header["format"] != _FORMAT
        or header["version"] != _VERSION
        or not isinstance(kdf, dict) or kdf.get("name") != "PBKDF2-HMAC-SHA256"
        or not isinstance(cipher, dict)
        or not isinstance(iterations, int) or isinstance(iterations, bool)
        or not (1 <= iterations <= _MAX_ITERATIONS)
        or len(salt) != _SALT_BYTES
        or len(nonce) != _NONCE_BYTES
        or len(mac) != _MAC_BYTES
    ):
        raise AuthenticationError("store is corrupt or tampered")

    enc_key, mac_key = _derive_keys(passphrase, salt, iterations)
    expected = hmac.new(
        mac_key, _DOMAIN + _canonical(header) + b"\x00" + ciphertext,
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(expected, mac):
        # Wrong passphrase and tampering are indistinguishable -- by design.
        raise AuthenticationError(
            "cannot open store: wrong passphrase or tampered/corrupt file"
        )
    plaintext = _keystream_xor(enc_key, nonce, ciphertext)
    return enc_key, mac_key, iterations, salt, plaintext


def _atomic_write_0600(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(path, 0o600)
    if os.name == "posix":  # fsync the directory so the rename is durable
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)


# --------------------------------------------------------------------------
# Encrypted key-value store
# --------------------------------------------------------------------------

class CryptoStore:
    """Encrypted-at-rest JSON key-value store in a single file.

    >>> store = CryptoStore("secrets.sarix", key_file="~/.sarix/key")
    >>> store.put("note", {"text": "hello"})
    >>> store.get("note")
    {'text': 'hello'}

    Values must be JSON-serialisable (same contract as sarix.memory).
    Every mutation re-encrypts the whole map with a fresh nonce and
    atomically replaces the file (0o600). See module docstring for the
    crypto seema -- this is NOT AES/SQLCipher.
    """

    def __init__(
        self,
        path: str | os.PathLike,
        passphrase: str | bytes | None = None,
        *,
        env_var: str | None = DEFAULT_ENV_VAR,
        key_file: str | os.PathLike | None = None,
        iterations: int = DEFAULT_ITERATIONS,
    ) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        secret = _resolve_passphrase(passphrase, env_var, key_file)
        try:
            if self.path.exists():
                try:
                    envelope = json.loads(self.path.read_text(encoding="utf-8"))
                except (ValueError, UnicodeDecodeError):
                    raise AuthenticationError(
                        "store is corrupt or tampered"
                    ) from None
                (self._enc_key, self._mac_key, self._iterations,
                 self._salt, plaintext) = _open_envelope(secret, envelope)
                try:
                    data = json.loads(plaintext.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    raise AuthenticationError(
                        "store is corrupt or tampered"
                    ) from None
                if not isinstance(data, dict):
                    raise AuthenticationError("store is corrupt or tampered")
                self._data: dict[str, Any] = data
                if os.name == "posix":
                    os.chmod(self.path, 0o600)
            else:
                if not (1 <= int(iterations) <= _MAX_ITERATIONS):
                    raise CryptoStoreError(
                        f"iterations must be 1..{_MAX_ITERATIONS}"
                    )
                self._iterations = int(iterations)
                self._salt = secrets.token_bytes(_SALT_BYTES)
                self._enc_key, self._mac_key = _derive_keys(
                    secret, self._salt, self._iterations
                )
                self._data = {}
                self._save_locked()
        finally:
            del secret

    def __repr__(self) -> str:  # never includes key material
        return f"CryptoStore(path={str(self.path)!r}, keys={len(self._data)})"

    # -- internals ---------------------------------------------------------

    def _save_locked(self) -> None:
        plaintext = _canonical(self._data)
        envelope = _seal(
            self._enc_key, self._mac_key, self._salt, self._iterations, plaintext
        )
        _atomic_write_0600(
            self.path,
            (json.dumps(envelope, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        )

    # -- public API --------------------------------------------------------

    def put(self, key: str, value: Any) -> bool:
        """Store JSON-serialisable *value* under *key*. Returns True."""
        if not isinstance(key, str) or not key.strip():
            raise ValueError("key must be a non-empty string")
        json.dumps(value)  # validate serialisable before mutating anything
        with self._lock:
            self._data[key] = copy.deepcopy(value)
            self._save_locked()
        return True

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            if key not in self._data:
                return default
            return copy.deepcopy(self._data[key])

    def delete(self, key: str) -> bool:
        """Delete *key*. Returns True if it existed."""
        with self._lock:
            if key not in self._data:
                return False
            del self._data[key]
            self._save_locked()
            return True

    def keys(self) -> list[str]:
        with self._lock:
            return sorted(self._data)

    def __contains__(self, key: object) -> bool:
        with self._lock:
            return key in self._data

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)


# --------------------------------------------------------------------------
# Audit external anchor
# --------------------------------------------------------------------------

def export_audit_anchor(
    audit_path: str | os.PathLike,
    anchor_path: str | os.PathLike | None = None,
) -> dict:
    """Snapshot the audit chain head as an externally-storable anchor.

    Returns ``{format, version, timestamp, count, head}`` and, if
    *anchor_path* is given, also writes it there as JSON (0o600,
    atomic). Refuses (ValueError) to anchor a chain that does not
    verify -- anchoring tampered history would launder it.

    Keep the anchor somewhere an attacker who can rewrite the log
    cannot reach; that separation is the entire security value.
    """
    log = AuditLog(audit_path)
    result = log.verify()
    if not result["ok"]:
        raise ValueError(
            f"audit chain broken at entry {result['broken_at']}; "
            "refusing to export an anchor for tampered history"
        )
    entries = log.entries()
    anchor = {
        "format": _ANCHOR_FORMAT,
        "version": _VERSION,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "count": len(entries),
        "head": entries[-1]["hash"] if entries else GENESIS_HASH,
    }
    if anchor_path is not None:
        _atomic_write_0600(
            Path(anchor_path),
            (json.dumps(anchor, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        )
    return anchor


def verify_audit_anchor(
    audit_path: str | os.PathLike,
    anchor: dict | str | os.PathLike,
) -> dict:
    """Check *audit_path* against an anchor dict or anchor JSON file path.

    The log may have grown since the anchor was taken: verification
    passes iff the chain verifies end-to-end, it has at least
    ``anchor["count"]`` entries, and the entry at that position still
    has hash ``anchor["head"]``. Truncation, rewriting (even with a
    fully recomputed self-consistent chain), or a broken chain fails.

    Returns ``{ok, count, head, anchored_count, anchored_head, reason}``
    where ``reason`` is None on success. A malformed anchor raises
    ValueError (caller error, not a verification result).
    """
    if not isinstance(anchor, dict):
        try:
            anchor = json.loads(Path(anchor).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"cannot read anchor: {exc}") from None
    count = anchor.get("count")
    head = anchor.get("head")
    if (
        anchor.get("format") != _ANCHOR_FORMAT
        or not isinstance(count, int) or isinstance(count, bool) or count < 0
        or not isinstance(head, str) or len(head) != 64
        or any(c not in "0123456789abcdef" for c in head)
        or not isinstance(anchor.get("timestamp"), str)
    ):
        raise ValueError("malformed audit anchor")

    log = AuditLog(audit_path)
    result = log.verify()
    entries = log.entries()
    current_head = entries[-1]["hash"] if entries else GENESIS_HASH
    out = {
        "ok": False,
        "count": len(entries),
        "head": current_head,
        "anchored_count": count,
        "anchored_head": head,
        "reason": None,
    }
    if not result["ok"]:
        out["reason"] = f"audit chain broken at entry {result['broken_at']}"
        return out
    if len(entries) < count:
        out["reason"] = (
            f"log truncated: {len(entries)} entries, anchor expects {count}"
        )
        return out
    anchored_now = GENESIS_HASH if count == 0 else entries[count - 1].get("hash")
    if not isinstance(anchored_now, str) or not hmac.compare_digest(anchored_now, head):
        out["reason"] = "head mismatch at anchored position (log rewritten?)"
        return out
    out["ok"] = True
    return out
