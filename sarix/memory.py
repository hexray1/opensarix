"""Sarix memory / routines (Lane 9).

Storage: SQLite via the Python 3.12 standard library (``sqlite3``).

ENCRYPTION TRUTH (sach, jhooth nahi):
    The standard library has NO SQLCipher and no transparent database
    encryption. This Wave 1 database is therefore PLAIN SQLite on disk --
    anyone who can read the file can read its contents. The only protection
    applied here is filesystem permission ``0o600`` (owner read/write only)
    on the database file, set at creation and re-applied on every open.
    Real at-rest encryption (SQLCipher or equivalent) is a Wave 2 item and
    is NOT present in this module. Do not store secrets here; this module
    actively refuses secret-looking keys (see ``_SECRET_MARKERS``).

What it stores:
    * key-value memory: ``remember`` / ``recall`` / ``forget``
      (values are JSON-encoded, so any JSON-serialisable value works).
    * task history: ``record_task(task, ok, summary)``.
    * routines: task patterns that succeeded 3+ times (``routines()``).
    * suggestions from past successful tasks (``suggest(task)``).
    * aggregate statistics (``stats()``).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone

__all__ = ["Memory", "SecretRefusedError"]

# Key names containing any of these markers are refused outright, so a
# password / API key / token can never land in this plain-text database.
# Matching is case-insensitive and separator-insensitive ("api-key",
# "api_key" and "apiKey" all match "apikey").
_SECRET_MARKERS = (
    "password",
    "passwd",
    "apikey",
    "token",
    "secret",
    "privatekey",
    "credential",
)


class SecretRefusedError(ValueError):
    """Raised when a secret-looking key is offered to ``remember``."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalise_key_name(key: str) -> str:
    """Lowercase and drop separators so 'api_key'/'api-key'/'apiKey' align."""
    return re.sub(r"[^a-z0-9]", "", key.lower())


def _is_secret_key(key: str) -> bool:
    normalised = _normalise_key_name(key)
    return any(marker in normalised for marker in _SECRET_MARKERS)


def _contains_secret_key(value: object) -> bool:
    """True if any nested dict key in *value* looks like a secret name."""
    if isinstance(value, dict):
        return any(
            (isinstance(k, str) and _is_secret_key(k))
            or _contains_secret_key(v)
            for k, v in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(_contains_secret_key(item) for item in value)
    return False


# Tokens that look like a variable slot (filename, number, url, email, path)
# are replaced by "<slot>" so similar tasks share one routine pattern, e.g.
# "file dhundho report.pdf" and "file dhundho invoice2024.pdf" both become
# "file dhundho <slot>".
_SLOT_RE = re.compile(
    r"^("
    r"https?://\S+"          # url
    r"|\S+@\S+"              # email
    r"|\S*/\S*"              # path-like
    r"|\S+\.[a-z0-9]{1,8}"   # filename with extension
    r"|\d[\d,._-]*"          # number / date-like
    r"|[0-9a-f]{16,}"        # long hex id
    r")$"
)


def _task_pattern(task: str) -> str:
    """Normalise a task string into a routine pattern."""
    text = re.sub(r"['\"`][^'\"`]*['\"`]", "<slot>", task.lower())
    tokens = re.findall(r"<slot>|[^\s,;:!?()\[\]{}]+", text)
    pattern_tokens = [
        token if token == "<slot>" or not _SLOT_RE.match(token) else "<slot>"
        for token in tokens
    ]
    return " ".join(pattern_tokens)


def _task_tokens(task: str) -> set[str]:
    """Meaningful (non-slot) tokens of a task, for similarity scoring."""
    return {t for t in _task_pattern(task).split() if t != "<slot>"}


class Memory:
    """SQLite-backed key-value memory + task history + routines.

    ``db_path`` is a filesystem path, or ``":memory:"`` for an ephemeral
    database (used by tests). On-disk files are forced to mode ``0o600``.
    The database itself is NOT encrypted (see module docstring).
    """

    def __init__(self, db_path: str) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        if self.db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(self.db_path))
            os.makedirs(parent, exist_ok=True)
            if not os.path.exists(self.db_path):
                # Create with 0o600 from the start: no window where the
                # file exists with looser (umask) permissions.
                fd = os.open(self.db_path, os.O_CREAT | os.O_WRONLY, 0o600)
                os.close(fd)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv (
                    key        TEXT PRIMARY KEY,
                    value      TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS task_history (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    task       TEXT NOT NULL,
                    pattern    TEXT NOT NULL,
                    ok         INTEGER NOT NULL,
                    summary    TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_task_history_pattern
                    ON task_history (pattern, ok);
                """
            )
            self._conn.commit()
        self._tighten_permissions()

    # -- internal ---------------------------------------------------------

    def _tighten_permissions(self) -> None:
        if self.db_path != ":memory:" and os.path.exists(self.db_path):
            os.chmod(self.db_path, 0o600)

    # -- key-value memory -------------------------------------------------

    def remember(self, key: str, value: object) -> bool:
        """Store *value* (JSON-serialisable) under *key*. Returns True.

        Raises SecretRefusedError for secret-looking key names (password,
        api_key, token, ...) or nested dict keys, and TypeError/ValueError
        for values that are not JSON-serialisable. Nothing is stored when
        an exception is raised.
        """
        if not isinstance(key, str) or not key.strip():
            raise ValueError("key must be a non-empty string")
        if _is_secret_key(key) or _contains_secret_key(value):
            raise SecretRefusedError(
                f"refusing to store secret-looking key {key!r}: "
                "Sarix memory is plain SQLite (no SQLCipher in stdlib), "
                "secrets belong in the OS keyring / environment, not here"
            )
        encoded = json.dumps(value)  # raises TypeError if not serialisable
        now = _now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO kv (key, value, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, encoded, now, now),
            )
            self._conn.commit()
        return True

    def recall(self, key: str, default: object = None) -> object:
        """Return the value stored under *key*, or *default* if absent."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM kv WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return default
        return json.loads(row["value"])

    def forget(self, key: str) -> bool:
        """Delete *key*. Returns True if it existed, False otherwise."""
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM kv WHERE key = ?", (key,)
            )
            self._conn.commit()
            return cursor.rowcount > 0

    def keys(self) -> list[str]:
        """All stored key names, sorted."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT key FROM kv ORDER BY key"
            ).fetchall()
        return [row["key"] for row in rows]

    # -- task history -----------------------------------------------------

    def record_task(self, task: str, ok: bool, summary: str = "") -> int:
        """Record one attempted task. Returns the history row id."""
        if not isinstance(task, str) or not task.strip():
            raise ValueError("task must be a non-empty string")
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO task_history (task, pattern, ok, summary, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (task, _task_pattern(task), 1 if ok else 0,
                 str(summary or ""), _now()),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def history(self, limit: int = 50) -> list[dict]:
        """Most recent task records first: {id, task, ok, summary, created_at}."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, task, ok, summary, created_at
                FROM task_history ORDER BY id DESC LIMIT ?
                """,
                (max(0, int(limit)),),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "task": row["task"],
                "ok": bool(row["ok"]),
                "summary": row["summary"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def stats(self) -> dict:
        """{total, success, failed, success_rate} over all recorded tasks.

        ``success_rate`` is a float in [0.0, 1.0] (0.0 when total is 0).
        """
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COUNT(*) AS total,
                       COALESCE(SUM(ok), 0) AS success
                FROM task_history
                """
            ).fetchone()
        total = int(row["total"])
        success = int(row["success"])
        return {
            "total": total,
            "success": success,
            "failed": total - success,
            "success_rate": (success / total) if total else 0.0,
        }

    # -- routines & suggestions -------------------------------------------

    def routines(self, min_count: int = 3) -> list[dict]:
        """Task patterns that succeeded at least ``min_count`` times.

        Similar tasks are grouped by pattern (slot-like tokens such as
        filenames/numbers/URLs collapse to ``<slot>``). Only successful
        runs count. Each routine: {pattern, count, example_task,
        last_summary, last_at}, sorted by count descending.
        """
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT pattern, COUNT(*) AS n
                FROM task_history
                WHERE ok = 1
                GROUP BY pattern
                HAVING n >= ?
                ORDER BY n DESC, pattern ASC
                """,
                (max(1, int(min_count)),),
            ).fetchall()
            routines = []
            for row in rows:
                latest = self._conn.execute(
                    """
                    SELECT task, summary, created_at
                    FROM task_history
                    WHERE ok = 1 AND pattern = ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (row["pattern"],),
                ).fetchone()
                routines.append(
                    {
                        "pattern": row["pattern"],
                        "count": int(row["n"]),
                        "example_task": latest["task"],
                        "last_summary": latest["summary"],
                        "last_at": latest["created_at"],
                    }
                )
        return routines

    def suggest(self, task: str, limit: int = 5) -> list[dict]:
        """Suggestions from past SUCCESSFUL tasks similar to *task*.

        Similarity is token overlap (Jaccard) over meaningful tokens.
        Returns [{task, summary, score, count}] best first, where *count*
        is how many times that exact task succeeded. Empty list when
        nothing similar has succeeded before -- no invented suggestions.
        """
        query_tokens = _task_tokens(task or "")
        if not query_tokens:
            return []
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT task, summary, COUNT(*) AS n, MAX(id) AS last_id
                FROM task_history
                WHERE ok = 1
                GROUP BY task
                """
            ).fetchall()
        suggestions = []
        for row in rows:
            tokens = _task_tokens(row["task"])
            if not tokens:
                continue
            overlap = len(query_tokens & tokens)
            if overlap == 0:
                continue
            score = overlap / len(query_tokens | tokens)
            suggestions.append(
                {
                    "task": row["task"],
                    "summary": row["summary"],
                    "score": round(score, 4),
                    "count": int(row["n"]),
                }
            )
        suggestions.sort(key=lambda s: (s["score"], s["count"]), reverse=True)
        return suggestions[: max(0, int(limit))]

    # -- lifecycle ----------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None  # type: ignore[assignment]

    def __enter__(self) -> "Memory":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
