"""Sarix append-only audit log with a SHA-256 hash chain (Wave 1, Lane 7).

Format: one JSON object per line (JSON Lines). Every entry carries
``prev_hash`` (the hash of the previous entry, or 64 zeroes for the first)
and its own ``hash`` = sha256 over the canonical JSON of
{seq, ts, event, prev_hash}. Editing, deleting or reordering any earlier
line breaks every link after it, and verify() reports the first broken
entry. This makes tampering *detectable*; it does not make the file
tamper-proof against someone who can rewrite the whole file and recompute
the chain -- that needs an external anchor, out of scope for Wave 1.

Safety properties:
- file permissions are forced to 0o600 on creation and on every append;
- secret-shaped values inside events are masked before they are hashed or
  written, so a credential can never land in the log in clear text;
- append() refuses to extend a chain that does not verify (fail closed)
  instead of silently building on top of tampered history;
- appends hold an exclusive file lock and fsync before returning.

Python 3.12, standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:  # package import (normal) / direct module import (fallback)
    from .policy import mask_secrets
except ImportError:  # pragma: no cover
    from policy import mask_secrets  # type: ignore

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore

__all__ = ["AuditLog", "GENESIS_HASH"]

GENESIS_HASH = "0" * 64


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _entry_hash(seq: int, ts: str, event: dict, prev_hash: str) -> str:
    payload = {"seq": seq, "ts": ts, "event": event, "prev_hash": prev_hash}
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _mask_value(value: Any) -> Any:
    """Recursively mask secret-shaped strings inside an event."""
    if isinstance(value, str):
        return mask_secrets(value)
    if isinstance(value, dict):
        return {str(k): _mask_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mask_value(v) for v in value]
    return value


class AuditLog:
    """Hash-chained JSON-Lines audit log at *path*.

    append(event) -> the stored entry dict {seq, ts, event, prev_hash, hash}
    verify()      -> {"ok": bool, "count": int, "broken_at": int | None}
                     broken_at is the 1-based line/seq of the first entry
                     that fails verification, or None when the chain is
                     intact. A missing or empty file is a valid empty
                     chain: {"ok": True, "count": 0, "broken_at": None}.
    """

    def __init__(self, path: str | os.PathLike) -> None:
        self.path = Path(path)

    # -- internals ---------------------------------------------------------

    def _read_lines(self) -> list[str]:
        if not self.path.exists():
            return []
        with self.path.open("r", encoding="utf-8") as fh:
            return [line for line in fh.read().splitlines() if line.strip()]

    def _check(self, lines: list[str]) -> tuple[bool, int | None, str]:
        """Return (ok, broken_at, last_hash) for raw *lines*."""
        prev_hash = GENESIS_HASH
        for index, line in enumerate(lines, start=1):
            try:
                entry = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                return False, index, prev_hash
            if not isinstance(entry, dict):
                return False, index, prev_hash
            seq = entry.get("seq")
            ts = entry.get("ts")
            event = entry.get("event")
            stored_prev = entry.get("prev_hash")
            stored_hash = entry.get("hash")
            if (seq != index or not isinstance(ts, str)
                    or not isinstance(event, dict)
                    or stored_prev != prev_hash
                    or not isinstance(stored_hash, str)):
                return False, index, prev_hash
            if _entry_hash(seq, ts, event, stored_prev) != stored_hash:
                return False, index, prev_hash
            prev_hash = stored_hash
        return True, None, prev_hash

    # -- public API --------------------------------------------------------

    def append(self, event: dict) -> dict:
        """Append *event* (a dict) and return the stored entry.

        Raises TypeError for a non-dict event and ValueError if the
        existing chain is broken (refusing to extend tampered history).
        """
        if not isinstance(event, dict):
            raise TypeError(f"audit event must be a dict, got {type(event).__name__}")

        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Open with 0o600 from the start so the file is never briefly
        # world-readable; chmod also fixes a pre-existing loose file.
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.fchmod(fd, 0o600)
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                with os.fdopen(os.dup(fd), "r", encoding="utf-8") as reader:
                    lines = [ln for ln in reader.read().splitlines() if ln.strip()]
                ok, broken_at, last_hash = self._check(lines)
                if not ok:
                    raise ValueError(
                        f"audit chain broken at entry {broken_at}; refusing to append")
                seq = len(lines) + 1
                ts = datetime.now(timezone.utc).isoformat()
                clean_event = _mask_value(event)
                entry = {
                    "seq": seq,
                    "ts": ts,
                    "event": clean_event,
                    "prev_hash": last_hash,
                    "hash": _entry_hash(seq, ts, clean_event, last_hash),
                }
                os.write(fd, (_canonical(entry) + "\n").encode("utf-8"))
                os.fsync(fd)
                return dict(entry)
            finally:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def verify(self) -> dict:
        """Check the whole chain; see class docstring for the shape."""
        lines = self._read_lines()
        ok, broken_at, _ = self._check(lines)
        return {"ok": ok, "count": len(lines), "broken_at": broken_at}

    def entries(self) -> list[dict]:
        """All stored entries, in order (unparseable lines are skipped).

        Convenience reader only -- trust decisions must use verify().
        """
        out: list[dict] = []
        for line in self._read_lines():
            try:
                entry = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(entry, dict):
                out.append(entry)
        return out
