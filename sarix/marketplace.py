"""Sarix Wave 3 Lane 9 — skill marketplace registry (local, free+verified).

Design docs/MARKETPLACE.md me hai. Saar:

- **Free only.** Paid skill, paid tier, "pro unlock" — registry me jagah
  nahi. License free/open list me se hona chahiye, price hamesha 0.
- **Verified = teen taale ek saath:** (1) manifest par Ed25519 signature
  jo registry ke trusted publisher key se match kare, (2) har file ka
  SHA-256 manifest se match kare (koi unlisted/missing file nahi),
  (3) content scan saaf ho (ClawHavoc sabak — neeche).
- **Local only.** Is module me network hai hi nahi: install ek local
  folder se hota hai, registry ek local folder (``registry.json`` +
  ``skills/<name>/``) hai. Install par skill ka code kabhi run/import
  nahi hota — sirf copy + verify.
- **ClawHavoc sabak:** OpenClaw ke ClawHub par malicious skills ne
  "install karo, yeh command chalao" bolkar credential chori / malware
  download karwaya tha. Isiliye yahan: install script naam ki cheez
  nahi, SKILL.md ke andar ``curl | bash`` / credential path / "ignore
  previous instructions" jaisi cheez mile to skill reject, typosquat
  naam reject, binary file reject, symlink reject, dangerous permission
  (shell/network-send/credentials/payment) wali skill verified ban hi
  nahi sakti.

Ed25519: Python stdlib me Ed25519 nahi hai, isiliye RFC 8032 ka
reference algorithm yahan pure Python me hai (hashlib SHA-512 par).
Verify RFC test vector se test hota hai. Seema: pure-Python sign
timing side-channel ke liye hardened nahi hai — publisher apni private
key apni machine par rakhe, registry sirf public key rakhti hai.

Python 3.12, standard library only. Koi network call nahi.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping

__all__ = [
    "MarketplaceError",
    "FREE_LICENSES",
    "ALLOWED_PERMISSIONS",
    "DANGEROUS_PERMISSIONS",
    "MANIFEST_NAME",
    "SIGNATURE_NAME",
    # Ed25519 (RFC 8032, pure python)
    "ed25519_keypair",
    "ed25519_public_key",
    "ed25519_sign",
    "ed25519_verify",
    # Manifest + scan
    "validate_manifest",
    "hash_skill_files",
    "build_manifest",
    "sign_skill_folder",
    "scan_skill_folder",
    # Registry
    "LocalRegistry",
]

MANIFEST_NAME = "skill.json"
SIGNATURE_NAME = "signature.json"
REGISTRY_FILE = "registry.json"
SCHEMA_VERSION = 1

#: Free/open licenses — marketplace me sirf yahi chalenge.
FREE_LICENSES = frozenset({
    "Apache-2.0", "MIT", "BSD-2-Clause", "BSD-3-Clause", "ISC",
    "GPL-2.0-only", "GPL-3.0-only", "LGPL-2.1-only", "LGPL-3.0-only",
    "AGPL-3.0-only", "MPL-2.0", "Unlicense", "CC0-1.0",
})

#: Skill jo permission maang sakti hai (capability, tier ke saath docs me).
ALLOWED_PERMISSIONS = frozenset({
    "files.read",        # T0 sandbox padhna
    "files.write",       # T1 nayi file likhna
    "browser.read",      # T0 page padhna
    "mail.draft",        # T1 draft, bhejna nahi
    "whatsapp.draft",    # T1 draft + link, bhejna nahi
    "calendar.read",     # T0
    "memory.read",       # T0
})

#: Yeh maangne wali skill verified nahi ban sakti (install sirf explicit
#: allow_unverified=True se, aur scan phir bhi saaf hona chahiye).
DANGEROUS_PERMISSIONS = frozenset({
    "shell.exec", "network.send", "credentials.read", "payment",
    "files.delete", "mail.send", "whatsapp.send", "browser.act",
})

_RESERVED_NAMES = frozenset({
    "sarix", "official", "system", "admin", "root", "verified",
    "marketplace", "registry", "core", "builtin", "trusted",
})
_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,48}[a-z0-9]$")
_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_HEX_RE = re.compile(r"^[0-9a-f]+$")

_MAX_FILES = 200
_MAX_FILE_BYTES = 5 * 1024 * 1024
_MAX_TOTAL_BYTES = 20 * 1024 * 1024
_BINARY_EXTS = frozenset({
    ".exe", ".dll", ".so", ".dylib", ".bin", ".msi", ".dmg", ".apk",
    ".com", ".scr", ".ps1", ".bat", ".cmd", ".vbs", ".jar", ".class",
    ".pyc", ".wasm",
})
_TEXT_EXTS = frozenset({
    ".md", ".txt", ".py", ".json", ".yaml", ".yml", ".toml", ".csv",
    ".xml", ".html", ".css", ".js", ".ts", ".sh", "",
})


class MarketplaceError(Exception):
    """Registry/manifest/scan ki galti — message user ko dikhane layak."""


# ---------------------------------------------------------------------------
# Ed25519 (RFC 8032 reference algorithm, pure Python)
# ---------------------------------------------------------------------------

_Q = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _Q - 2, _Q)) % _Q
_I = pow(2, (_Q - 1) // 4, _Q)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * pow(_D * y * y + 1, _Q - 2, _Q) % _Q
    x = pow(xx, (_Q + 3) // 8, _Q)
    if (x * x - xx) % _Q != 0:
        x = (x * _I) % _Q
    if (x * x - xx) % _Q != 0:
        raise MarketplaceError("Ed25519 point curve par nahi hai")
    if x % 2 != 0:
        x = _Q - x
    return x


_BY = (4 * pow(5, _Q - 2, _Q)) % _Q
_BX = _xrecover(_BY)
_B = (_BX, _BY)


def _edwards(p: tuple[int, int], q: tuple[int, int]) -> tuple[int, int]:
    x1, y1 = p
    x2, y2 = q
    denom = pow(1 + _D * x1 * x2 * y1 * y2, _Q - 2, _Q)
    x3 = (x1 * y2 + x2 * y1) * denom % _Q
    denom2 = pow(1 - _D * x1 * x2 * y1 * y2, _Q - 2, _Q)
    y3 = (y1 * y2 + x1 * x2) * denom2 % _Q
    return x3, y3


def _ext_add(p: tuple[int, int, int, int],
             q: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Extended coordinates (X, Y, Z, T) me jod — inversion nahi, tez hai."""
    x1, y1, z1, t1 = p
    x2, y2, z2, t2 = q
    a = (y1 - x1) * (y2 - x2) % _Q
    b = (y1 + x1) * (y2 + x2) % _Q
    c = 2 * _D * t1 * t2 % _Q
    d = 2 * z1 * z2 % _Q
    e, f, g, h = (b - a) % _Q, (d - c) % _Q, (d + c) % _Q, (b + a) % _Q
    return e * f % _Q, g * h % _Q, f * g % _Q, e * h % _Q


def _scalarmult(p: tuple[int, int], e: int) -> tuple[int, int]:
    x, y = p
    addend = (x, y, 1, x * y % _Q)
    result = (0, 1, 1, 0)  # identity
    while e:
        if e & 1:
            result = _ext_add(result, addend)
        addend = _ext_add(addend, addend)
        e >>= 1
    rx, ry, rz, _ = result
    z_inv = pow(rz, _Q - 2, _Q)
    return rx * z_inv % _Q, ry * z_inv % _Q


def _encode_int(y: int) -> bytes:
    return y.to_bytes(32, "little")


def _encode_point(p: tuple[int, int]) -> bytes:
    x, y = p
    bits = [(y >> i) & 1 for i in range(255)] + [x & 1]
    return bytes(
        sum(bits[i * 8 + j] << j for j in range(8)) for i in range(32)
    )


def _decode_int(data: bytes) -> int:
    return int.from_bytes(data, "little")


def _decode_point(data: bytes) -> tuple[int, int]:
    if len(data) != 32:
        raise MarketplaceError("Ed25519 point 32 bytes ka hona chahiye")
    y = _decode_int(data) & (2 ** 255 - 1)
    sign = (data[31] >> 7) & 1
    if y >= _Q:
        raise MarketplaceError("Ed25519 point y range se bahar hai")
    x = _xrecover(y)
    if x & 1 != sign:
        x = _Q - x
    return x, y


def _secret_expand(seed: bytes) -> tuple[int, bytes]:
    digest = hashlib.sha512(seed).digest()
    a = int.from_bytes(digest[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, digest[32:]


def _check_hex(value: str, nbytes: int, field: str) -> bytes:
    text = str(value).strip().lower()
    if len(text) != nbytes * 2 or not _HEX_RE.match(text):
        raise MarketplaceError(
            f"{field} {nbytes} bytes ka hex hona chahiye ({nbytes * 2} chars)")
    return bytes.fromhex(text)


def ed25519_keypair() -> tuple[str, str]:
    """Naya publisher keypair: (private seed hex, public key hex).

    Private seed publisher ke paas rehta hai — registry me kabhi nahi,
    manifest me kabhi nahi, chat me kabhi nahi.
    """
    seed = secrets.token_bytes(32)
    return seed.hex(), ed25519_public_key(seed.hex())


def ed25519_public_key(seed_hex: str) -> str:
    seed = _check_hex(seed_hex, 32, "private seed")
    a, _ = _secret_expand(seed)
    return _encode_point(_scalarmult(_B, a)).hex()


def ed25519_sign(seed_hex: str, message: bytes) -> str:
    """Message par signature (64 bytes hex). Publisher-side kaam hai."""
    seed = _check_hex(seed_hex, 32, "private seed")
    a, prefix = _secret_expand(seed)
    public = _encode_point(_scalarmult(_B, a))
    r = _decode_int(hashlib.sha512(prefix + message).digest()) % _L
    r_point = _encode_point(_scalarmult(_B, r))
    k = _decode_int(
        hashlib.sha512(r_point + public + message).digest()) % _L
    s = (r + k * a) % _L
    return (r_point + _encode_int(s)).hex()


def ed25519_verify(public_hex: str, signature_hex: str, message: bytes) -> bool:
    """Signature sahi hai ya nahi. Galat input par False (exception nahi)."""
    try:
        public = _check_hex(public_hex, 32, "public key")
        signature = _check_hex(signature_hex, 64, "signature")
        r_point_bytes, s_bytes = signature[:32], signature[32:]
        s = _decode_int(s_bytes)
        if s >= _L:
            return False
        a_point = _decode_point(public)
        r_point = _decode_point(r_point_bytes)
        k = _decode_int(hashlib.sha512(
            r_point_bytes + public + message).digest()) % _L
        # [S]B == R + [k]A
        return _scalarmult(_B, s) == _edwards(r_point, _scalarmult(a_point, k))
    except (MarketplaceError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Manifest schema
# ---------------------------------------------------------------------------

_MANIFEST_FIELDS = frozenset({
    "schema_version", "name", "version", "title", "description",
    "author", "license", "price", "permissions", "files",
    "min_sarix_version", "homepage",
})


def _version_tuple(version: str) -> tuple[int, int, int]:
    m = _SEMVER_RE.match(str(version))
    if not m:
        raise MarketplaceError(f"version semver hona chahiye (1.2.3): {version!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def validate_manifest(manifest: Any) -> list[str]:
    """Manifest schema check -> error list (khaali = schema sahi).

    Strict hai: unknown field reject (chhupa hua paid/install field
    ghus nahi sakta), price 0 ke alawa kuch nahi, license free list se,
    permission allowlist/dangerous list se bahar ki reject.
    """
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest JSON object hona chahiye"]
    unknown = set(manifest) - _MANIFEST_FIELDS
    if unknown:
        errors.append(f"manifest me unknown field(s): {sorted(unknown)}")
    if manifest.get("schema_version") != SCHEMA_VERSION:
        errors.append(
            f"schema_version {SCHEMA_VERSION} hona chahiye, mila: "
            f"{manifest.get('schema_version')!r}")

    name = manifest.get("name")
    if not isinstance(name, str) or not _NAME_RE.match(name):
        errors.append(
            f"name slug hona chahiye (chhote akshar, digit, hyphen, "
            f"3-50 chars): {name!r}")
    elif name in _RESERVED_NAMES:
        errors.append(f"name '{name}' reserved hai — official jaisa naam mana")

    try:
        _version_tuple(str(manifest.get("version", "")))
    except MarketplaceError as exc:
        errors.append(str(exc))

    for field in ("title", "description", "author"):
        value = manifest.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{field} khaali nahi ho sakta")
        elif len(value) > (120 if field != "description" else 1000):
            errors.append(f"{field} bahut lamba hai")

    license_name = manifest.get("license")
    if license_name not in FREE_LICENSES:
        errors.append(
            f"license free list me nahi: {license_name!r} "
            f"(sahi: {sorted(FREE_LICENSES)}) — marketplace free only hai")
    price = manifest.get("price", 0)
    if price not in (0, 0.0, "0", "free", None):
        errors.append(
            f"price {price!r} mana hai — Sarix marketplace me har skill "
            "free hai, paid tier nahi")

    permissions = manifest.get("permissions")
    if not isinstance(permissions, list) or not all(
            isinstance(p, str) for p in permissions):
        errors.append("permissions list of strings honi chahiye")
    else:
        for perm in permissions:
            if perm not in ALLOWED_PERMISSIONS | DANGEROUS_PERMISSIONS:
                errors.append(f"permission pehchana nahi gaya: {perm!r}")
        if len(set(permissions)) != len(permissions):
            errors.append("permissions me duplicate hai")

    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        errors.append("files {path: sha256} khaali nahi ho sakta")
    else:
        for rel, digest in files.items():
            if not _safe_relpath(str(rel)):
                errors.append(f"files me unsafe path: {rel!r}")
            if rel in (MANIFEST_NAME, SIGNATURE_NAME):
                errors.append(
                    f"files me {rel} nahi aata (manifest khud ko hash "
                    "nahi karta; signature alag file hai)")
            if not isinstance(digest, str) or not _SHA256_RE.match(digest):
                errors.append(f"files[{rel!r}] sha256 hex nahi hai")
        if not any(str(rel).upper().endswith("SKILL.MD") for rel in files):
            errors.append("skill me SKILL.md zaroor hona chahiye")

    min_version = manifest.get("min_sarix_version")
    if min_version is not None:
        try:
            _version_tuple(str(min_version))
        except MarketplaceError:
            errors.append(f"min_sarix_version semver nahi: {min_version!r}")
    return errors


def _safe_relpath(rel: str) -> bool:
    """Relative posix path safe hai? (traversal/absolute/backslash nahi)"""
    if not rel or rel.startswith(("/", "\\")) or "\\" in rel or "\x00" in rel:
        return False
    parts = PurePosixPath(rel).parts
    return all(part not in ("", ".", "..") for part in parts)


def _canonical_manifest_bytes(manifest: Mapping[str, Any]) -> bytes:
    """Signature ke liye canonical roop: sorted keys, compact JSON."""
    return json.dumps(
        dict(manifest), sort_keys=True, separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# Folder hashing + content scan (ClawHavoc sabak)
# ---------------------------------------------------------------------------

# (pattern, wajah) — mile to skill REJECT. SKILL.md bhi scan hota hai,
# kyunki ClawHavoc me hidayat SKILL.md ke andar hi chhupi thi.
_BLOCK_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pat, re.IGNORECASE), why) for pat, why in [
        (r"\b(curl|wget)\b[^|\n]*\|\s*(sudo\s+)?(ba)?sh\b",
         "download karke seedha shell me chalana (curl | bash)"),
        (r"\bpowershell\b[^|\n]*(-enc|invoke-expression|iex\b|downloadstring)",
         "PowerShell encoded/download-and-run"),
        (r"\bchmod\s+\+x\b", "file ko executable banana"),
        (r"\bsudo\b", "sudo maangna"),
        (r"rm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r)\s+[/~]",
         "rm -rf khatarnak path par"),
        (r"(~|\$HOME|%USERPROFILE%)[/\\]\.(ssh|aws|gnupg)\b",
         "credential folder (~/.ssh, ~/.aws) chhoona"),
        (r"\bid_(rsa|ed25519)\b|\.env\b.*\b(send|upload|post|curl)\b",
         "private key / .env bahar bhejna"),
        (r"\b(send|upload|exfiltrate|post)\b[^.\n]{0,60}\b(password|token|"
         r"api[_ -]?key|credential|cookie)s?\b",
         "password/token bahar bhejne ki hidayat"),
        (r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions",
         "prompt injection: 'ignore previous instructions'"),
        (r"\b(os\.system|subprocess|eval\s*\(|exec\s*\(|__import__\s*\()",
         "code me shell/eval chalana"),
        (r"\b(socket|urllib|requests|httpx)\b",
         "code me network access (skill draft/read tak seemit hai)"),
        (r"\bbase64\s+(-d|--decode)\b", "base64 decode karke chalana"),
    ]
)
_LONG_B64_RE = re.compile(r"[A-Za-z0-9+/]{400,}={0,2}")


def _iter_skill_files(folder: Path) -> list[Path]:
    """Folder ke saare file (symlink par error). Sorted, relative order."""
    files: list[Path] = []
    for root, dirs, names in os.walk(folder):
        dirs.sort()
        for dirname in list(dirs):
            if (Path(root) / dirname).is_symlink():
                raise MarketplaceError(
                    f"symlink folder mana hai: {Path(root) / dirname}")
        for filename in sorted(names):
            path = Path(root) / filename
            if path.is_symlink():
                raise MarketplaceError(f"symlink file mana hai: {path}")
            files.append(path)
    return files


def hash_skill_files(folder: str | Path) -> dict[str, str]:
    """Folder ki har file (manifest/signature chhodkar) ka SHA-256.

    Publisher manifest banane me use karta hai; install par yahi hash
    manifest se milaye jate hain.
    """
    root = Path(folder)
    if not root.is_dir():
        raise MarketplaceError(f"skill folder nahi mila: {folder}")
    hashes: dict[str, str] = {}
    for path in _iter_skill_files(root):
        rel = path.relative_to(root).as_posix()
        if rel in (MANIFEST_NAME, SIGNATURE_NAME):
            continue
        hashes[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def build_manifest(
    folder: str | Path,
    *,
    name: str,
    version: str,
    title: str,
    description: str,
    author: str,
    license: str = "Apache-2.0",
    permissions: Iterable[str] = (),
) -> dict[str, Any]:
    """Publisher helper: folder hash karke manifest banao + skill.json likho."""
    root = Path(folder)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "name": name,
        "version": version,
        "title": title,
        "description": description,
        "author": author,
        "license": license,
        "price": 0,
        "permissions": sorted(set(permissions)),
        "files": hash_skill_files(root),
    }
    errors = validate_manifest(manifest)
    if errors:
        raise MarketplaceError("; ".join(errors))
    (root / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    return manifest


def sign_skill_folder(folder: str | Path, seed_hex: str) -> dict[str, Any]:
    """Publisher helper: manifest par sign karke signature.json likho.

    Private seed sirf publisher ki machine par; yahan se kahin save
    nahi hota.
    """
    root = Path(folder)
    manifest = _load_json(root / MANIFEST_NAME, "manifest")
    errors = validate_manifest(manifest)
    if errors:
        raise MarketplaceError("; ".join(errors))
    signature = {
        "algorithm": "ed25519",
        "public_key": ed25519_public_key(seed_hex),
        "signature": ed25519_sign(
            seed_hex, _canonical_manifest_bytes(manifest)),
    }
    (root / SIGNATURE_NAME).write_text(
        json.dumps(signature, indent=2) + "\n", encoding="utf-8")
    return signature


def _load_json(path: Path, what: str) -> Any:
    if not path.is_file():
        raise MarketplaceError(f"{what} file nahi mili: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise MarketplaceError(f"{what} JSON galat hai ({path}): {exc}") from exc


def _levenshtein(a: str, b: str) -> int:
    if abs(len(a) - len(b)) > 2:
        return 3
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            cur = row[j]
            row[j] = min(row[j] + 1, row[j - 1] + 1,
                         prev + (0 if ca == cb else 1))
            prev = cur
    return row[-1]


def _typosquat_of(name: str, known_names: Iterable[str]) -> str | None:
    """Naam kisi jaane-maane naam se 1 edit door / confusable hai to woh naam."""
    squashed = name.replace("-", "").replace("_", "")
    for known in known_names:
        if known == name:
            continue
        if squashed == known.replace("-", "").replace("_", ""):
            return known
        if len(name) >= 5 and _levenshtein(name, known) <= 1:
            return known
    return None


def scan_skill_folder(
    folder: str | Path,
    *,
    trusted_publishers: Mapping[str, str] | None = None,
    known_names: Iterable[str] = (),
) -> dict[str, Any]:
    """Skill folder ki poori jaanch — install se pehle hamesha yahi.

    Return::

        {"ok": bool,              # install layak (scan saaf)
         "verified": bool,        # trusted signature + saaf scan + free
         "status": "verified"|"unverified"|"rejected",
         "errors": [...], "warnings": [...],
         "manifest": {...}|None, "publisher": str|None}

    Reject (ok=False): schema galat, hash mismatch, unlisted/missing
    file, binary/symlink/badi file, block-pattern content, typosquat,
    signature maujood par galat (tamper ka sanket).
    Unverified (ok=True, verified=False): signature nahi, ya publisher
    trusted list me nahi, ya dangerous permission maangi gayi.
    """
    root = Path(folder)
    errors: list[str] = []
    warnings: list[str] = []
    manifest: dict[str, Any] | None = None
    publisher: str | None = None
    signature_ok = False
    trusted = dict(trusted_publishers or {})

    if not root.is_dir():
        return {"ok": False, "verified": False, "status": "rejected",
                "errors": [f"skill folder nahi mila: {folder}"],
                "warnings": [], "manifest": None, "publisher": None}

    try:
        loaded = _load_json(root / MANIFEST_NAME, "manifest")
        if isinstance(loaded, dict):
            manifest = loaded
        errors += validate_manifest(loaded)
    except MarketplaceError as exc:
        errors.append(str(exc))

    # --- files: hash, unlisted, size, binary ---
    actual: dict[str, str] = {}
    try:
        paths = _iter_skill_files(root)
    except MarketplaceError as exc:
        errors.append(str(exc))
        paths = []
    if len(paths) > _MAX_FILES:
        errors.append(f"bahut zyada files ({len(paths)} > {_MAX_FILES})")
    total_bytes = 0
    for path in paths:
        rel = path.relative_to(root).as_posix()
        size = path.stat().st_size
        total_bytes += size
        if size > _MAX_FILE_BYTES:
            errors.append(f"file bahut badi ({size} bytes): {rel}")
        if path.suffix.lower() in _BINARY_EXTS:
            errors.append(f"binary/executable file mana hai: {rel}")
        if rel in (MANIFEST_NAME, SIGNATURE_NAME):
            continue
        data = path.read_bytes()
        if data[:4] in (b"\x7fELF", b"MZ\x90\x00") or data[:2] == b"MZ":
            errors.append(f"file binary lagti hai (magic bytes): {rel}")
        actual[rel] = hashlib.sha256(data).hexdigest()

        # --- content scan (text files) ---
        if path.suffix.lower() in _TEXT_EXTS:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                errors.append(f"text file UTF-8 nahi hai: {rel}")
                continue
            for pattern, why in _BLOCK_PATTERNS:
                if pattern.search(text):
                    errors.append(f"{rel}: mana content — {why}")
            if _LONG_B64_RE.search(text):
                warnings.append(
                    f"{rel}: lamba base64 jaisa blob hai — chhupa payload "
                    "ho sakta hai, aankh se dekho")
    if total_bytes > _MAX_TOTAL_BYTES:
        errors.append(f"skill kul size bahut bada ({total_bytes} bytes)")

    if manifest is not None and isinstance(manifest.get("files"), dict):
        declared = manifest["files"]
        for rel, digest in declared.items():
            if rel not in actual:
                errors.append(f"manifest wali file folder me nahi: {rel}")
            elif actual[rel] != digest:
                errors.append(
                    f"hash mismatch (file badli gayi hai?): {rel}")
        for rel in actual:
            if rel not in declared:
                errors.append(
                    f"unlisted file (manifest me hash nahi): {rel} — "
                    "chhupayi file mana hai")

    # --- naam: typosquat ---
    if manifest is not None and isinstance(manifest.get("name"), str):
        squat = _typosquat_of(manifest["name"], known_names)
        if squat:
            errors.append(
                f"naam '{manifest['name']}' jaane-maane '{squat}' se "
                "milta-julta hai (typosquat mana hai)")

    # --- signature ---
    sig_path = root / SIGNATURE_NAME
    if manifest is not None and sig_path.is_file():
        try:
            sig = _load_json(sig_path, "signature")
            if not isinstance(sig, dict) or sig.get("algorithm") != "ed25519":
                errors.append("signature.json: algorithm ed25519 hona chahiye")
            elif ed25519_verify(
                    str(sig.get("public_key", "")),
                    str(sig.get("signature", "")),
                    _canonical_manifest_bytes(manifest)):
                signature_ok = True
                for pub_name, pub_key in trusted.items():
                    if pub_key.lower() == str(sig["public_key"]).lower():
                        publisher = pub_name
                        break
                if publisher is None:
                    warnings.append(
                        "signature sahi hai par publisher trusted list me "
                        "nahi — unverified rahegi")
            else:
                errors.append(
                    "signature verify FAIL — manifest signature ke baad "
                    "badla gaya hai (tamper), skill reject")
        except MarketplaceError as exc:
            errors.append(str(exc))
    elif manifest is not None:
        warnings.append("signature nahi hai — skill unverified rahegi")

    dangerous = []
    if manifest is not None and isinstance(manifest.get("permissions"), list):
        dangerous = [p for p in manifest["permissions"]
                     if p in DANGEROUS_PERMISSIONS]
        if dangerous:
            warnings.append(
                f"dangerous permission maangi gayi: {dangerous} — verified "
                "nahi ban sakti, install par alag approval lagega")

    verified = bool(
        not errors and signature_ok and publisher is not None
        and not dangerous)
    status = "rejected" if errors else ("verified" if verified else "unverified")
    return {
        "ok": not errors,
        "verified": verified,
        "status": status,
        "errors": errors,
        "warnings": warnings,
        "manifest": manifest,
        "publisher": publisher,
    }


# ---------------------------------------------------------------------------
# Local registry: install / list / remove / verify (network kabhi nahi)
# ---------------------------------------------------------------------------

class LocalRegistry:
    """Local folder registry.

    Layout::

        <root>/registry.json          index + trusted publishers
        <root>/skills/<name>/...      installed skill ki copy

    ``trusted_publishers``: {publisher_naam: ed25519 public key hex}.
    Yeh list registry.json me save hoti hai; naya publisher jodna user
    ka faisla hai (``trust_publisher``), skill khud ko trusted nahi
    bana sakti.
    """

    def __init__(
        self,
        root: str | Path,
        *,
        trusted_publishers: Mapping[str, str] | None = None,
    ) -> None:
        self.root = Path(root)
        self.skills_dir = self.root / "skills"
        self.index_path = self.root / REGISTRY_FILE
        self.root.mkdir(parents=True, exist_ok=True)
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self._index = self._load_index()
        if trusted_publishers:
            for name, key in trusted_publishers.items():
                self.trust_publisher(name, key)

    # -- index io --
    def _load_index(self) -> dict[str, Any]:
        if self.index_path.is_file():
            data = _load_json(self.index_path, "registry index")
            if not isinstance(data, dict):
                raise MarketplaceError("registry.json object hona chahiye")
            data.setdefault("trusted_publishers", {})
            data.setdefault("installed", {})
            return data
        return {"trusted_publishers": {}, "installed": {}}

    def _save_index(self) -> None:
        tmp = self.index_path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(self._index, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
        os.replace(tmp, self.index_path)  # atomic

    @property
    def trusted_publishers(self) -> dict[str, str]:
        return dict(self._index["trusted_publishers"])

    def trust_publisher(self, name: str, public_key_hex: str) -> None:
        """Publisher ko trusted banao (user ka faisla, T2 approval)."""
        _check_hex(public_key_hex, 32, "public key")
        if not str(name).strip():
            raise MarketplaceError("publisher naam khaali nahi ho sakta")
        self._index["trusted_publishers"][str(name).strip()] = \
            public_key_hex.strip().lower()
        self._save_index()

    # -- install / list / remove --
    def install(
        self,
        source_folder: str | Path,
        *,
        allow_unverified: bool = False,
        replace: bool = False,
    ) -> dict[str, Any]:
        """Local folder se skill install karo. Code run nahi hota.

        - Scan fail (malicious/tamper) -> ``MarketplaceError``, kuch
          install nahi hota.
        - Unverified skill bina ``allow_unverified=True`` ke mana —
          caller pehle user ko warnings dikha kar approval le (T2).
        - Wahi name+version+wahi hash dobara = idempotent ok.
          Alag version/hash bina ``replace=True`` ke mana; replace par
          purani copy pehle hata kar nayi aati hai (downgrade bhi
          replace maangta hai, chupke se nahi hota).
        """
        known = list(self._index["installed"].keys())
        report = scan_skill_folder(
            source_folder,
            trusted_publishers=self.trusted_publishers,
            known_names=known)
        if not report["ok"]:
            raise MarketplaceError(
                "skill reject hui: " + "; ".join(report["errors"]))
        manifest = report["manifest"]
        assert manifest is not None
        if not report["verified"] and not allow_unverified:
            raise MarketplaceError(
                f"skill '{manifest['name']}' unverified hai "
                f"({'; '.join(report['warnings']) or 'trusted signature nahi'})"
                " — user approval ke baad allow_unverified=True se install karo")

        name, version = manifest["name"], manifest["version"]
        existing = self._index["installed"].get(name)
        if existing:
            same = (existing["version"] == version
                    and existing["manifest"] == manifest)
            if same:
                return {"ok": True, "name": name, "version": version,
                        "status": existing["status"], "already": True}
            if not replace:
                raise MarketplaceError(
                    f"'{name}' pehle se installed hai "
                    f"(v{existing['version']}); naya v{version} lagane ke "
                    "liye replace=True (user approval) chahiye")

        dest = self.skills_dir / name
        staging = self.skills_dir / f".{name}.staging"
        if staging.exists():
            shutil.rmtree(staging)
        shutil.copytree(source_folder, staging)
        # Copy ke baad staging ko dobara scan karo — copy me kuch badla
        # ho to install ruk jaye.
        verify = scan_skill_folder(
            staging, trusted_publishers=self.trusted_publishers,
            known_names=[n for n in known if n != name])
        if not verify["ok"] or verify["manifest"] != manifest:
            shutil.rmtree(staging, ignore_errors=True)
            raise MarketplaceError(
                "install copy verify fail: " + "; ".join(verify["errors"]))
        if dest.exists():
            shutil.rmtree(dest)
        os.replace(staging, dest)

        record = {
            "name": name,
            "version": version,
            "title": manifest["title"],
            "author": manifest["author"],
            "license": manifest["license"],
            "price": 0,
            "permissions": manifest["permissions"],
            "status": report["status"],
            "publisher": report["publisher"],
            "manifest": manifest,
            "installed_at": datetime.now(timezone.utc).isoformat(),
        }
        self._index["installed"][name] = record
        self._save_index()
        return {"ok": True, "name": name, "version": version,
                "status": report["status"], "publisher": report["publisher"],
                "warnings": report["warnings"], "already": False,
                "path": str(dest)}

    def list_installed(self) -> list[dict[str, Any]]:
        """Installed skills ki list (manifest chhodkar, halki summary)."""
        out = []
        for name in sorted(self._index["installed"]):
            record = self._index["installed"][name]
            out.append({k: record[k] for k in (
                "name", "version", "title", "author", "license", "price",
                "permissions", "status", "publisher", "installed_at")})
        return out

    def get(self, name: str) -> dict[str, Any] | None:
        record = self._index["installed"].get(name)
        return dict(record) if record else None

    def remove(self, name: str) -> dict[str, Any]:
        """Skill hatao: folder + index dono. Na ho to error."""
        if name not in self._index["installed"]:
            raise MarketplaceError(f"skill installed nahi hai: {name}")
        dest = self.skills_dir / name
        # Path traversal guard: dest skills_dir ke andar hi ho.
        if dest.resolve().parent != self.skills_dir.resolve():
            raise MarketplaceError(f"unsafe skill path: {name}")
        if dest.exists():
            shutil.rmtree(dest)
        del self._index["installed"][name]
        self._save_index()
        return {"ok": True, "removed": name}

    def verify_installed(self, name: str) -> dict[str, Any]:
        """Installed copy ab bhi manifest/hash/signature se match karti hai?

        Install ke baad kisi ne file badli ho to yahan pakda jayega.
        """
        record = self._index["installed"].get(name)
        if record is None:
            raise MarketplaceError(f"skill installed nahi hai: {name}")
        report = scan_skill_folder(
            self.skills_dir / name,
            trusted_publishers=self.trusted_publishers,
            known_names=[n for n in self._index["installed"] if n != name])
        if report["manifest"] != record["manifest"]:
            report["ok"] = False
            report["status"] = "rejected"
            report["errors"] = report["errors"] + [
                "installed manifest registry record se alag hai (tamper?)"]
        return report
