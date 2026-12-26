"""Sarix crypto box: AEAD-equivalent sealed box + signed audit anchor
(Wave 3, Lane 4).

CRYPTO SEEMA / LIMITS -- sach, jhooth nahi (read this before trusting it):

Construction (Python standard library only -- checked 2026-12-26:
``cryptography``, ``nacl`` and ``Crypto`` are all NOT installed on this
machine, and Sarix's zero-dependency rule means none is added here):

    key derivation : PBKDF2-HMAC-SHA256 (``hashlib.pbkdf2_hmac``,
                     600,000 iterations by default, fresh random
                     16-byte salt per box)
    subkeys        : HKDF-Expand (RFC 5869, HMAC-SHA256) from the
                     PBKDF2 master key with distinct ``info`` labels
                     for encryption, MAC and anchor-signing keys --
                     one key is never used for two jobs
    encryption     : HMAC-SHA256 in counter mode as a keystream
                     (block i = HMAC(enc_key, domain || nonce || i)),
                     XORed with the plaintext; fresh random 16-byte
                     (128-bit) nonce per seal
    authentication : encrypt-then-MAC -- HMAC-SHA256(mac_key,
                     domain || canonical header || len(aad) || aad ||
                     len(ciphertext) || ciphertext), verified with
                     ``hmac.compare_digest`` *before* any decryption.
                     Wrong passphrase and tampering raise the same
                     error, so an attacker cannot tell which it was.

This gives the same *shape* of guarantee as an AEAD (confidentiality +
integrity + optional associated data), and HMAC-as-PRF counter mode +
encrypt-then-MAC is sound in theory *if* a nonce is never reused under
the same key (random 128-bit nonces make reuse negligible) and the
implementation is correct. It is still a **custom construction, not a
vetted/audited AEAD**: this is **NOT AES**, NOT AES-GCM, NOT
ChaCha20-Poly1305 and NOT SQLCipher, and it must never be marketed as
"AES encryption" or "bank-grade". **Wave 4 replaces this with
SQLCipher / a real AEAD library** (``cryptography`` AES-GCM or
ChaCha20-Poly1305) once a dependency is approved; the versioned
envelope format exists so that migration can detect old boxes.

What changed vs the Wave 2 ``sarix.crypto_store`` construction:
HKDF domain-separated subkeys (incl. a dedicated signing key),
domain separation inside every keystream block, length-prefixed MAC
framing (no field-boundary ambiguity), caller-supplied associated
data (AAD) bound into the MAC, and a **signed** audit anchor (Wave 2's
anchor was unsigned -- anyone could forge one; here forging requires
the passphrase). ``migrate_crypto_store`` moves a Wave 2 KV store onto
this box without touching the old file.

Remaining seema (unchanged, stated plainly):
* Passphrase entropy is the ceiling. PBKDF2 is not memory-hard
  (unlike scrypt/Argon2): a stolen box + weak passphrase can be
  brute-forced offline, just slower. Use a long random passphrase.
* No forward secrecy: passphrase compromise decrypts every box, past
  and future, and lets an attacker forge signed anchors.
* Rollback is NOT detected for a box/KV file: replacing it with an
  older valid copy (or deleting it) cannot be detected from the file
  alone. The signed audit anchor detects log rewrite/truncation only
  if the anchor itself is kept somewhere the attacker cannot rewrite
  *and* the signing passphrase stays secret.
* Plaintext and derived keys live in process memory while in use;
  Python cannot guarantee memory zeroisation and no side-channel
  resistance is claimed.
* Ciphertext length leaks plaintext length (stream construction, no
  padding); file existence/access timing are visible.
* ``BoxKV`` encrypts the whole map as one blob (key names hidden),
  single writer only -- concurrent writers overwrite each other.
* This module does NOT encrypt ``sarix/memory.py``'s SQLite database;
  that stays plain SQLite (0o600) until Wave 4 SQLCipher.

Key handling: passphrase is an explicit ``str``/``bytes`` argument
(minimum 12 bytes). It and all derived keys are never printed, logged,
returned, or included in ``repr``/exception messages.

Python 3.12, standard library only.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import importlib.util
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
    "CryptoBoxError",
    "BoxAuthenticationError",
    "seal",
    "open_sealed",
    "seal_to_bytes",
    "open_from_bytes",
    "BoxKV",
    "migrate_crypto_store",
    "sign_audit_anchor",
    "verify_signed_audit_anchor",
    "backend_info",
    "DEFAULT_ITERATIONS",
]

DEFAULT_ITERATIONS = 600_000  # OWASP recommendation for PBKDF2-HMAC-SHA256
_MAX_ITERATIONS = 5_000_000  # header cap: tampered huge value must not DoS open
_SALT_BYTES = 16
_NONCE_BYTES = 16
_MAC_BYTES = 32
_MIN_PASSPHRASE_BYTES = 12
_MAX_PLAINTEXT_BYTES = 64 * 1024 * 1024
_FORMAT = "sarix-crypto-box"
_ANCHOR_FORMAT = "sarix-signed-audit-anchor"
_VERSION = 1
_DOMAIN = b"sarix-crypto-box/v1\x00"
_STREAM_DOMAIN = b"sarix-crypto-box/v1/stream\x00"
_ANCHOR_DOMAIN = b"sarix-signed-audit-anchor/v1\x00"
_CIPHER_NAME = "HMAC-SHA256-CTR+encrypt-then-MAC (NOT AES)"
_KDF_NAME = "PBKDF2-HMAC-SHA256"


class CryptoBoxError(Exception):
    """Base error. Messages never contain key material."""


class BoxAuthenticationError(CryptoBoxError):
    """Wrong passphrase OR tampered/corrupt box -- deliberately the
    same error, so an attacker cannot tell which one it was."""


# --------------------------------------------------------------------------
# Backend check (sach: koi AEAD library available nahi hai)
# --------------------------------------------------------------------------

def backend_info() -> dict:
    """Report which real AEAD libraries are importable right now.

    Diagnostic only -- this module always uses the stdlib construction
    above, even if a library appears later; switching to AES-GCM /
    ChaCha20-Poly1305 is a deliberate Wave 4 change, not a silent one.
    """
    libs = {}
    for name in ("cryptography", "nacl", "Crypto"):
        libs[name] = importlib.util.find_spec(name) is not None
    return {
        "construction": _CIPHER_NAME,
        "kdf": _KDF_NAME,
        "aead_libraries_available": libs,
        "using_aead_library": False,
    }


# --------------------------------------------------------------------------
# Primitives
# --------------------------------------------------------------------------

def _passphrase_bytes(passphrase: str | bytes) -> bytes:
    if isinstance(passphrase, str):
        raw = passphrase.encode("utf-8")
    elif isinstance(passphrase, (bytes, bytearray)):
        raw = bytes(passphrase)
    else:
        raise CryptoBoxError("passphrase must be str or bytes")
    if len(raw) < _MIN_PASSPHRASE_BYTES:
        raise CryptoBoxError(
            f"passphrase too short (minimum {_MIN_PASSPHRASE_BYTES} bytes); "
            "use a long random passphrase"
        )
    return raw


def _check_iterations(iterations: int) -> int:
    if (not isinstance(iterations, int) or isinstance(iterations, bool)
            or not (1 <= iterations <= _MAX_ITERATIONS)):
        raise CryptoBoxError(f"iterations must be 1..{_MAX_ITERATIONS}")
    return iterations


def _hkdf_expand(prk: bytes, info: bytes, length: int = 32) -> bytes:
    """HKDF-Expand (RFC 5869) with HMAC-SHA256."""
    out = b""
    block = b""
    counter = 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]),
                         hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


def _derive_subkeys(passphrase: bytes, salt: bytes,
                    iterations: int) -> tuple[bytes, bytes, bytes]:
    """PBKDF2 master -> HKDF-separated (enc_key, mac_key, sign_key)."""
    master = hashlib.pbkdf2_hmac("sha256", passphrase, salt, iterations,
                                  dklen=32)
    try:
        return (
            _hkdf_expand(master, b"sarix-crypto-box/v1/enc"),
            _hkdf_expand(master, b"sarix-crypto-box/v1/mac"),
            _hkdf_expand(master, b"sarix-crypto-box/v1/sign"),
        )
    finally:
        del master


def _keystream_xor(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    if len(data) > _MAX_PLAINTEXT_BYTES:
        raise CryptoBoxError("plaintext too large for one box")
    out = bytearray()
    counter = 0
    offset = 0
    while offset < len(data):
        block = hmac.new(
            enc_key,
            _STREAM_DOMAIN + nonce + counter.to_bytes(8, "big"),
            hashlib.sha256,
        ).digest()
        chunk = data[offset:offset + len(block)]
        # int XOR: fast and exact for equal-length chunk/block prefix.
        mixed = int.from_bytes(chunk, "big") ^ int.from_bytes(
            block[:len(chunk)], "big")
        out += mixed.to_bytes(len(chunk), "big")
        offset += len(chunk)
        counter += 1
    return bytes(out)


def _canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _b64encode(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64decode(text: Any) -> bytes:
    if not isinstance(text, str):
        raise BoxAuthenticationError("box is corrupt or tampered")
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError):
        raise BoxAuthenticationError("box is corrupt or tampered") from None


def _mac(mac_key: bytes, header: dict, aad: bytes, ciphertext: bytes) -> bytes:
    """Encrypt-then-MAC over length-prefixed fields (no ambiguity)."""
    h = hmac.new(mac_key, digestmod=hashlib.sha256)
    h.update(_DOMAIN)
    header_bytes = _canonical(header)
    h.update(len(header_bytes).to_bytes(8, "big"))
    h.update(header_bytes)
    h.update(len(aad).to_bytes(8, "big"))
    h.update(aad)
    h.update(len(ciphertext).to_bytes(8, "big"))
    h.update(ciphertext)
    return h.digest()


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
    if os.name == "posix":  # fsync dir so the rename is durable
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)


# --------------------------------------------------------------------------
# Sealed box (AEAD-equivalent shape: confidentiality + integrity + AAD)
# --------------------------------------------------------------------------

def seal(plaintext: bytes, passphrase: str | bytes, *,
         aad: bytes = b"", iterations: int = DEFAULT_ITERATIONS) -> dict:
    """Seal *plaintext* into a JSON-serialisable envelope dict.

    *aad* (associated data) is not stored and not encrypted, but is
    bound into the MAC: ``open_sealed`` must be given the exact same
    *aad* or authentication fails. Use it to bind a box to its context
    (e.g. ``aad=b"boxkv:v1"``), so a box cannot be transplanted.
    Fresh random salt AND nonce on every call.
    """
    if not isinstance(plaintext, (bytes, bytearray)):
        raise CryptoBoxError("plaintext must be bytes")
    if not isinstance(aad, (bytes, bytearray)):
        raise CryptoBoxError("aad must be bytes")
    iterations = _check_iterations(iterations)
    secret = _passphrase_bytes(passphrase)
    salt = secrets.token_bytes(_SALT_BYTES)
    nonce = secrets.token_bytes(_NONCE_BYTES)
    try:
        enc_key, mac_key, _sign_key = _derive_subkeys(secret, salt, iterations)
    finally:
        del secret
    header = {
        "format": _FORMAT,
        "version": _VERSION,
        "kdf": {"name": _KDF_NAME, "iterations": iterations,
                "salt": _b64encode(salt)},
        "cipher": {"name": _CIPHER_NAME, "nonce": _b64encode(nonce)},
    }
    ciphertext = _keystream_xor(enc_key, nonce, bytes(plaintext))
    mac = _mac(mac_key, header, bytes(aad), ciphertext)
    return {**header, "ciphertext": _b64encode(ciphertext),
            "mac": _b64encode(mac)}


def open_sealed(envelope: Any, passphrase: str | bytes, *,
                aad: bytes = b"") -> bytes:
    """Verify MAC (constant-time) then decrypt. Returns plaintext bytes.

    Wrong passphrase, wrong *aad*, or any tampering (header, nonce,
    salt, iterations, ciphertext, MAC) all raise the same
    ``BoxAuthenticationError``. Decryption never runs on unauthenticated
    data.
    """
    if not isinstance(aad, (bytes, bytearray)):
        raise CryptoBoxError("aad must be bytes")
    if not isinstance(envelope, dict):
        raise BoxAuthenticationError("box is corrupt or tampered")
    try:
        header = {"format": envelope["format"],
                  "version": envelope["version"],
                  "kdf": envelope["kdf"],
                  "cipher": envelope["cipher"]}
        kdf, cipher = header["kdf"], header["cipher"]
        iterations = kdf["iterations"]
        salt = _b64decode(kdf["salt"])
        nonce = _b64decode(cipher["nonce"])
        ciphertext = _b64decode(envelope["ciphertext"])
        mac = _b64decode(envelope["mac"])
    except (KeyError, TypeError):
        raise BoxAuthenticationError("box is corrupt or tampered") from None
    if (
        header["format"] != _FORMAT
        or header["version"] != _VERSION
        or not isinstance(kdf, dict) or kdf.get("name") != _KDF_NAME
        or not isinstance(cipher, dict) or cipher.get("name") != _CIPHER_NAME
        or not isinstance(iterations, int) or isinstance(iterations, bool)
        or not (1 <= iterations <= _MAX_ITERATIONS)
        or len(salt) != _SALT_BYTES
        or len(nonce) != _NONCE_BYTES
        or len(mac) != _MAC_BYTES
        or len(ciphertext) > _MAX_PLAINTEXT_BYTES
    ):
        raise BoxAuthenticationError("box is corrupt or tampered")

    secret = _passphrase_bytes(passphrase)
    try:
        enc_key, mac_key, _sign_key = _derive_subkeys(secret, salt, iterations)
    finally:
        del secret
    expected = _mac(mac_key, header, bytes(aad), ciphertext)
    if not hmac.compare_digest(expected, mac):
        raise BoxAuthenticationError(
            "cannot open box: wrong passphrase/aad or tampered/corrupt data")
    return _keystream_xor(enc_key, nonce, ciphertext)


def seal_to_bytes(plaintext: bytes, passphrase: str | bytes, *,
                  aad: bytes = b"",
                  iterations: int = DEFAULT_ITERATIONS) -> bytes:
    """``seal`` + JSON-encode the envelope to bytes (for files/blobs)."""
    envelope = seal(plaintext, passphrase, aad=aad, iterations=iterations)
    return (json.dumps(envelope, indent=2, sort_keys=True) + "\n").encode("utf-8")


def open_from_bytes(data: bytes, passphrase: str | bytes, *,
                    aad: bytes = b"") -> bytes:
    """Inverse of ``seal_to_bytes``."""
    try:
        envelope = json.loads(bytes(data).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, TypeError):
        raise BoxAuthenticationError("box is corrupt or tampered") from None
    return open_sealed(envelope, passphrase, aad=aad)


# --------------------------------------------------------------------------
# Encrypted KV on the box + Wave 2 migration raasta
# --------------------------------------------------------------------------

_BOXKV_AAD = b"sarix-crypto-box/boxkv/v1"


class BoxKV:
    """Encrypted-at-rest JSON key-value store backed by ``seal``.

    Same contract as Wave 2 ``CryptoStore`` (JSON-serialisable values,
    whole map one blob, atomic 0o600 replace, fresh salt+nonce per
    save) but on the Wave 3 box with AAD binding, so a BoxKV file
    cannot be opened as a bare box or vice versa.
    """

    def __init__(self, path: str | os.PathLike, passphrase: str | bytes,
                 *, iterations: int = DEFAULT_ITERATIONS) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._iterations = _check_iterations(iterations)
        self._secret = _passphrase_bytes(passphrase)
        if self.path.exists():
            plaintext = open_from_bytes(self.path.read_bytes(),
                                        self._secret, aad=_BOXKV_AAD)
            try:
                data = json.loads(plaintext.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise BoxAuthenticationError(
                    "store is corrupt or tampered") from None
            if not isinstance(data, dict):
                raise BoxAuthenticationError("store is corrupt or tampered")
            self._data: dict[str, Any] = data
            if os.name == "posix":
                os.chmod(self.path, 0o600)
        else:
            self._data = {}
            self._save_locked()

    def __repr__(self) -> str:  # never includes key material
        return f"BoxKV(path={str(self.path)!r}, keys={len(self._data)})"

    def _save_locked(self) -> None:
        blob = seal_to_bytes(_canonical(self._data), self._secret,
                             aad=_BOXKV_AAD, iterations=self._iterations)
        _atomic_write_0600(self.path, blob)

    def put(self, key: str, value: Any) -> bool:
        if not isinstance(key, str) or not key.strip():
            raise ValueError("key must be a non-empty string")
        json.dumps(value)  # validate serialisable before mutating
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


def migrate_crypto_store(old_path: str | os.PathLike,
                         new_path: str | os.PathLike,
                         passphrase: str | bytes, *,
                         new_passphrase: str | bytes | None = None,
                         iterations: int = DEFAULT_ITERATIONS) -> dict:
    """Migrate a Wave 2 ``CryptoStore`` file onto a Wave 3 ``BoxKV``.

    Raasta: open old store with *passphrase* (wrong passphrase fails
    before anything is written), copy every key into a new ``BoxKV``
    at *new_path* (optionally under *new_passphrase*), then re-open
    the new file and verify every key/value round-trips. The old file
    is left untouched -- deleting it is the caller's explicit decision
    after verifying. Refuses to overwrite an existing *new_path*.

    Returns ``{"migrated_keys": int, "new_path": str}`` -- never key
    material or values.
    """
    old_path, new_path = Path(old_path), Path(new_path)
    if new_path.exists():
        raise CryptoBoxError(
            f"destination already exists, refusing to overwrite: {new_path}")
    if old_path.resolve() == new_path.resolve():
        raise CryptoBoxError("old and new path must differ")
    try:
        from .crypto_store import CryptoStore
    except ImportError:  # pragma: no cover
        from crypto_store import CryptoStore  # type: ignore

    old = CryptoStore(old_path, passphrase=passphrase)
    snapshot = {key: old.get(key) for key in old.keys()}

    target_pass = new_passphrase if new_passphrase is not None else passphrase
    new = BoxKV(new_path, target_pass, iterations=iterations)
    for key in sorted(snapshot):
        new.put(key, snapshot[key])

    reopened = BoxKV(new_path, target_pass, iterations=iterations)
    if reopened.keys() != sorted(snapshot) or any(
            reopened.get(k) != v for k, v in snapshot.items()):
        raise CryptoBoxError(
            "migration verification failed; old store left untouched, "
            "do not delete it")
    return {"migrated_keys": len(snapshot), "new_path": str(new_path)}


# --------------------------------------------------------------------------
# Signed audit anchor (Wave 2 anchor unsigned tha -- yeh signed hai)
# --------------------------------------------------------------------------

def _anchor_signature(sign_key: bytes, anchor_body: dict) -> bytes:
    body = _canonical(anchor_body)
    h = hmac.new(sign_key, digestmod=hashlib.sha256)
    h.update(_ANCHOR_DOMAIN)
    h.update(len(body).to_bytes(8, "big"))
    h.update(body)
    return h.digest()


def sign_audit_anchor(audit_path: str | os.PathLike,
                      passphrase: str | bytes, *,
                      anchor_path: str | os.PathLike | None = None,
                      iterations: int = DEFAULT_ITERATIONS) -> dict:
    """Snapshot the audit chain head and SIGN it with the passphrase.

    Returns ``{format, version, timestamp, count, head, kdf,
    signature}`` and optionally writes it to *anchor_path* (0o600,
    atomic). Refuses (ValueError) to sign a chain that does not
    verify -- signing tampered history would launder it.

    Unlike the Wave 2 unsigned anchor, an attacker who rewrites the
    log cannot forge a matching anchor without the passphrase, and
    cannot edit count/head/timestamp in an existing anchor either.
    Keep the anchor outside the attacker's reach anyway: signature +
    separation together are the security value.
    """
    iterations = _check_iterations(iterations)
    log = AuditLog(audit_path)
    result = log.verify()
    if not result["ok"]:
        raise ValueError(
            f"audit chain broken at entry {result['broken_at']}; "
            "refusing to sign an anchor for tampered history")
    entries = log.entries()
    salt = secrets.token_bytes(_SALT_BYTES)
    body = {
        "format": _ANCHOR_FORMAT,
        "version": _VERSION,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "count": len(entries),
        "head": entries[-1]["hash"] if entries else GENESIS_HASH,
        "kdf": {"name": _KDF_NAME, "iterations": iterations,
                "salt": _b64encode(salt)},
    }
    secret = _passphrase_bytes(passphrase)
    try:
        _enc, _mac_key, sign_key = _derive_subkeys(secret, salt, iterations)
    finally:
        del secret
    anchor = {**body,
              "signature": _b64encode(_anchor_signature(sign_key, body))}
    if anchor_path is not None:
        _atomic_write_0600(
            Path(anchor_path),
            (json.dumps(anchor, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    return anchor


def verify_signed_audit_anchor(audit_path: str | os.PathLike,
                               anchor: dict | str | os.PathLike,
                               passphrase: str | bytes) -> dict:
    """Verify a signed anchor against the log at *audit_path*.

    Order matters: signature is checked FIRST (constant-time), so a
    forged/edited anchor or wrong passphrase fails before any log
    comparison. Then the chain must verify end-to-end, have at least
    ``anchor["count"]`` entries (growth is fine), and still carry
    ``anchor["head"]`` at the anchored position -- truncation or a
    full history rewrite with a recomputed self-consistent chain both
    fail.

    Returns ``{ok, count, head, anchored_count, anchored_head,
    reason}``; ``reason`` is None on success. A structurally malformed
    anchor raises ValueError (caller error, not a verdict).
    """
    if not isinstance(anchor, dict):
        try:
            anchor = json.loads(Path(anchor).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"cannot read anchor: {exc}") from None
    count, head = anchor.get("count"), anchor.get("head")
    kdf = anchor.get("kdf")
    if (
        anchor.get("format") != _ANCHOR_FORMAT
        or anchor.get("version") != _VERSION
        or not isinstance(count, int) or isinstance(count, bool) or count < 0
        or not isinstance(head, str) or len(head) != 64
        or any(c not in "0123456789abcdef" for c in head)
        or not isinstance(anchor.get("timestamp"), str)
        or not isinstance(kdf, dict) or kdf.get("name") != _KDF_NAME
        or not isinstance(kdf.get("iterations"), int)
        or isinstance(kdf.get("iterations"), bool)
        or not (1 <= kdf["iterations"] <= _MAX_ITERATIONS)
    ):
        raise ValueError("malformed signed audit anchor")
    try:
        salt = _b64decode(kdf["salt"])
        signature = _b64decode(anchor["signature"])
    except (KeyError, BoxAuthenticationError):
        raise ValueError("malformed signed audit anchor") from None
    if len(salt) != _SALT_BYTES or len(signature) != _MAC_BYTES:
        raise ValueError("malformed signed audit anchor")

    body = {k: anchor[k] for k in
            ("format", "version", "timestamp", "count", "head", "kdf")}
    secret = _passphrase_bytes(passphrase)
    try:
        _enc, _mac_key, sign_key = _derive_subkeys(
            secret, salt, kdf["iterations"])
    finally:
        del secret

    log = AuditLog(audit_path)
    entries = log.entries()
    out = {
        "ok": False,
        "count": len(entries),
        "head": entries[-1]["hash"] if entries else GENESIS_HASH,
        "anchored_count": count,
        "anchored_head": head,
        "reason": None,
    }
    expected = _anchor_signature(sign_key, body)
    if not hmac.compare_digest(expected, signature):
        out["reason"] = ("anchor signature mismatch "
                         "(forged/edited anchor or wrong passphrase)")
        return out
    result = log.verify()
    if not result["ok"]:
        out["reason"] = f"audit chain broken at entry {result['broken_at']}"
        return out
    if len(entries) < count:
        out["reason"] = (f"log truncated: {len(entries)} entries, "
                         f"anchor expects {count}")
        return out
    anchored_now = GENESIS_HASH if count == 0 else entries[count - 1].get("hash")
    if (not isinstance(anchored_now, str)
            or not hmac.compare_digest(anchored_now, head)):
        out["reason"] = "head mismatch at anchored position (log rewritten?)"
        return out
    out["ok"] = True
    return out
