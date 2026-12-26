"""Sarix Linux/file operator (Wave 1, Lane 3).

Sandbox-jailed file operations, Python 3.12 stdlib only.

Contract (~/workspace/sarix/CONTRACT.md):
    LinuxOperator(sandbox_dir).execute(action) -> StepResult
    Action     = {"kind": str, "params": dict, "description": str}
    StepResult = {"ok": bool, "action": Action, "output": str,
                  "data": dict, "error": str | None, "seconds": float}

Supported kinds: file_find, file_list, file_read, file_write,
file_rename, file_delete.

Safety rules (non-negotiable):
  * Every path is resolved (symlinks included) and must stay inside the
    sandbox. ``../`` escapes, absolute paths outside the sandbox, and
    symlinks (file or parent directory) pointing outside are rejected
    with ok=False. Nothing outside the sandbox is ever touched.
  * file_delete NEVER deletes: it moves the entry into
    ``sandbox/.trash/`` (name collisions get a numeric suffix).
  * file_read returns at most 100 KiB; larger files are truncated and
    flagged in data["truncated"].
  * file_find returns at most 50 matches and never follows symlinked
    directories; ``.trash`` is excluded from search.
  * execute() never raises for a bad action: failures come back as a
    StepResult with ok=False and a human-readable error. Every result
    carries "seconds" (wall time of the operation).

Param names (aliases accepted so planner/intent lanes can use any of
these spellings):
  file_find:   pattern|name|query|filename, optional dir|path|root
  file_list:   path|dir (default ".")
  file_read:   path|file
  file_write:  path|file, content|text, optional append (bool)
  file_rename: path|src|source|old|from  +  new_name|dst|dest|
               destination|new_path|to
               A bare destination name (no path separator) renames in
               place (same folder); a destination with a separator or
               an absolute path is taken relative to the sandbox
               (absolute must still be inside the sandbox).
  file_delete: path|file

All paths reported in output/data are sandbox-relative (POSIX style),
except "." for the sandbox root itself.
"""

from __future__ import annotations

import fnmatch
import os
import shutil
import time
from pathlib import Path

MAX_READ_BYTES = 100 * 1024  # file_read cap: 100 KiB
MAX_FIND_RESULTS = 50        # file_find cap
TRASH_DIRNAME = ".trash"

_SUPPORTED = {
    "file_find",
    "file_list",
    "file_read",
    "file_write",
    "file_rename",
    "file_delete",
}


class _Reject(Exception):
    """Internal: action must be refused (jail escape / bad params)."""


class LinuxOperator:
    """File operator jailed inside ``sandbox_dir``.

    The sandbox directory is created if it does not exist. If it exists
    as a regular file, ValueError is raised (constructor misuse, not an
    action failure).
    """

    def __init__(self, sandbox_dir):
        raw = Path(sandbox_dir).expanduser()
        if raw.exists() and not raw.is_dir():
            raise ValueError(f"sandbox_dir is not a directory: {sandbox_dir!r}")
        raw.mkdir(parents=True, exist_ok=True)
        # Fully resolved root: every jail check is against this.
        self.sandbox = raw.resolve()
        self.sandbox_dir = str(self.sandbox)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def execute(self, action):
        """Run one Action dict, always return a StepResult dict."""
        start = time.perf_counter()
        if not isinstance(action, dict):
            action = {"kind": "unknown", "params": {}, "description": ""}
        kind = action.get("kind")
        params = action.get("params") or {}
        try:
            if kind not in _SUPPORTED:
                raise _Reject(f"unsupported action kind: {kind!r}")
            if not isinstance(params, dict):
                raise _Reject("action params must be a dict")
            handler = getattr(self, "_do_" + kind)
            output, data = handler(params)
            return self._result(True, action, output, data, None, start)
        except _Reject as exc:
            return self._result(False, action, "", {}, str(exc), start)
        except OSError as exc:
            return self._result(False, action, "", {}, f"{type(exc).__name__}: {exc}", start)
        except Exception as exc:  # never leak an exception to the caller
            return self._result(False, action, "", {}, f"{type(exc).__name__}: {exc}", start)

    @staticmethod
    def _result(ok, action, output, data, error, start):
        return {
            "ok": bool(ok),
            "action": action,
            "output": output,
            "data": data,
            "error": error,
            "seconds": max(0.0, time.perf_counter() - start),
        }

    # ------------------------------------------------------------------
    # Sandbox jail
    # ------------------------------------------------------------------
    def _inside(self, resolved: Path) -> bool:
        return resolved == self.sandbox or self.sandbox in resolved.parents

    def _lexical(self, raw) -> Path:
        """Absolute, lexically-normalised path WITHOUT resolving symlinks."""
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            raise _Reject("path is required")
        p = Path(str(raw)).expanduser()
        if not p.is_absolute():
            p = self.sandbox / p
        # abspath normalises ../ and ./ lexically, keeps symlinks intact.
        return Path(os.path.abspath(p))

    def _resolve(self, raw, *, allow_root=False) -> Path:
        """Resolve ``raw`` (symlinks included) and enforce the jail.

        Returns the fully-resolved path inside the sandbox, or raises
        _Reject. This is what stops ../, absolute-outside and symlink
        escapes (a symlink file/dir pointing outside resolves outside).
        """
        lexical = self._lexical(raw)
        resolved = lexical.resolve(strict=False)
        if not self._inside(resolved):
            raise _Reject(f"path escapes sandbox: {raw!r}")
        if resolved == self.sandbox and not allow_root:
            raise _Reject("path is the sandbox root itself")
        return resolved

    def _resolve_for_move(self, raw) -> Path:
        """Jail-checked path for rename/delete.

        The resolved target must be inside the sandbox (symlink escape
        rejected), but the operation itself acts on the lexical path so
        that renaming/trashing a symlink moves the link, not its target.
        """
        lexical = self._lexical(raw)
        resolved = lexical.resolve(strict=False)
        if not self._inside(resolved):
            raise _Reject(f"path escapes sandbox: {raw!r}")
        if lexical == self.sandbox or resolved == self.sandbox:
            raise _Reject("path is the sandbox root itself")
        return lexical

    def _rel(self, path: Path) -> str:
        """Sandbox-relative POSIX path for reporting (lexical if needed)."""
        try:
            rel = Path(os.path.abspath(path)).relative_to(self.sandbox)
        except ValueError:
            try:
                rel = Path(path).resolve(strict=False).relative_to(self.sandbox)
            except ValueError:
                return str(path)
        return rel.as_posix() if str(rel) != "." else "."

    @staticmethod
    def _pick(params, *names, required=True, default=None):
        for name in names:
            if name in params and params[name] is not None:
                return params[name]
        if required:
            raise _Reject(f"missing param: one of {', '.join(names)}")
        return default

    # ------------------------------------------------------------------
    # file_find
    # ------------------------------------------------------------------
    def _do_file_find(self, params):
        pattern = self._pick(params, "pattern", "name", "query", "filename")
        pattern = str(pattern).strip()
        if not pattern:
            raise _Reject("file_find pattern is empty")
        root_raw = self._pick(params, "dir", "path", "root",
                              required=False, default=".")
        root = self._resolve(root_raw, allow_root=True)
        if not root.exists():
            raise _Reject(f"search directory does not exist: {root_raw!r}")
        if not root.is_dir():
            raise _Reject(f"search path is not a directory: {root_raw!r}")

        needle = pattern.lower()
        is_glob = any(ch in pattern for ch in "*?[")

        def matches(name: str) -> bool:
            low = name.lower()
            if is_glob:
                return fnmatch.fnmatchcase(low, needle)
            return needle in low

        found = []
        truncated = False
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            # Never descend into trash or symlinked directories.
            kept = []
            for d in dirnames:
                full = Path(dirpath) / d
                if Path(dirpath) == self.sandbox and d == TRASH_DIRNAME:
                    continue
                if full.is_symlink():
                    # A symlinked dir may match by name, but is never
                    # entered; it is reported only if it points inside.
                    if matches(d) and self._inside(full.resolve(strict=False)):
                        found.append(full)
                    continue
                kept.append(d)
                if matches(d):
                    found.append(full)
            dirnames[:] = sorted(kept)
            for name in sorted(filenames):
                if not matches(name):
                    continue
                full = Path(dirpath) / name
                # Skip symlinks whose target escapes the sandbox.
                if full.is_symlink() and not self._inside(full.resolve(strict=False)):
                    continue
                found.append(full)
            if len(found) > MAX_FIND_RESULTS:
                truncated = True
                break

        found.sort(key=lambda p: self._rel(p))
        if len(found) > MAX_FIND_RESULTS:
            truncated = True
            found = found[:MAX_FIND_RESULTS]

        results = []
        for p in found:
            if p.is_symlink():
                kind = "symlink"
            elif p.is_dir():
                kind = "dir"
            else:
                kind = "file"
            results.append({"name": p.name, "path": self._rel(p), "type": kind})

        output = "\n".join(r["path"] for r in results) or "(no matches)"
        data = {
            "pattern": pattern,
            "results": results,
            "paths": [r["path"] for r in results],
            "count": len(results),
            "truncated": truncated,
        }
        return output, data

    # ------------------------------------------------------------------
    # file_list
    # ------------------------------------------------------------------
    def _do_file_list(self, params):
        raw = self._pick(params, "path", "dir", required=False, default=".")
        target = self._resolve(raw, allow_root=True)
        if not target.exists():
            raise _Reject(f"path does not exist: {raw!r}")
        if not target.is_dir():
            raise _Reject(f"path is not a directory: {raw!r}")

        entries = []
        for child in sorted(target.iterdir(), key=lambda p: p.name.lower()):
            if child.is_symlink():
                kind = "symlink"
            elif child.is_dir():
                kind = "dir"
            elif child.is_file():
                kind = "file"
            else:
                kind = "other"
            try:
                size = child.lstat().st_size if kind == "file" else None
            except OSError:
                size = None
            entries.append({
                "name": child.name,
                "path": self._rel(child),
                "type": kind,
                "size": size,
            })

        output = "\n".join(
            e["name"] + ("/" if e["type"] == "dir" else "") for e in entries
        ) or "(empty)"
        data = {"path": self._rel(target), "entries": entries,
                "count": len(entries)}
        return output, data

    # ------------------------------------------------------------------
    # file_read
    # ------------------------------------------------------------------
    def _do_file_read(self, params):
        raw = self._pick(params, "path", "file")
        target = self._resolve(raw)
        if not target.exists():
            raise _Reject(f"file does not exist: {raw!r}")
        if not target.is_file():
            raise _Reject(f"path is not a file: {raw!r}")

        size = target.stat().st_size
        with open(target, "rb") as fh:
            blob = fh.read(MAX_READ_BYTES)
        truncated = size > MAX_READ_BYTES
        content = blob.decode("utf-8", errors="replace")
        data = {
            "path": self._rel(target),
            "content": content,
            "size": size,
            "bytes_read": len(blob),
            "truncated": truncated,
        }
        return content, data

    # ------------------------------------------------------------------
    # file_write
    # ------------------------------------------------------------------
    def _do_file_write(self, params):
        raw = self._pick(params, "path", "file")
        content = self._pick(params, "content", "text")
        if isinstance(content, bytes):
            content = content.decode("utf-8", errors="replace")
        if not isinstance(content, str):
            raise _Reject("file_write content must be a string")
        append = bool(params.get("append", False))

        target = self._resolve(raw)  # symlink-to-outside rejected here
        if target.exists() and target.is_dir():
            raise _Reject(f"path is a directory: {raw!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        # Re-check after creating parents (parent could have been a
        # symlink planted in between; cheap and closes the hole).
        target = self._resolve(raw)
        if target.exists() and target.is_dir():
            raise _Reject(f"path is a directory: {raw!r}")

        mode = "a" if append else "w"
        with open(target, mode, encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        size = target.stat().st_size
        verb = "Appended to" if append else "Wrote"
        output = f"{verb} {self._rel(target)} ({size} bytes)"
        data = {
            "path": self._rel(target),
            "size": size,
            "bytes_written": len(content.encode("utf-8")),
            "append": append,
        }
        return output, data

    # ------------------------------------------------------------------
    # file_rename
    # ------------------------------------------------------------------
    def _do_file_rename(self, params):
        src_raw = self._pick(params, "path", "src", "source", "old", "from")
        dst_raw = self._pick(params, "new_name", "dst", "dest",
                             "destination", "new_path", "to")
        src = self._resolve_for_move(src_raw)
        if not os.path.lexists(src):
            raise _Reject(f"file does not exist: {src_raw!r}")

        dst_str = str(dst_raw)
        if not dst_str.strip():
            raise _Reject("new name is empty")
        dst_path = Path(dst_str).expanduser()
        if dst_path.is_absolute():
            dst_lexical = Path(os.path.abspath(dst_path))
        elif os.sep in dst_str or (os.altsep and os.altsep in dst_str):
            # Path-like destination: relative to the sandbox root.
            dst_lexical = Path(os.path.abspath(self.sandbox / dst_path))
        else:
            # Bare name: rename in place, same folder as the source.
            dst_lexical = src.parent / dst_str

        dst_resolved = dst_lexical.resolve(strict=False)
        if not self._inside(dst_resolved):
            raise _Reject(f"destination escapes sandbox: {dst_raw!r}")
        if dst_lexical == self.sandbox or dst_resolved == self.sandbox:
            raise _Reject("destination is the sandbox root itself")
        if os.path.abspath(dst_lexical) == os.path.abspath(src):
            raise _Reject("source and destination are the same")
        if os.path.lexists(dst_lexical):
            raise _Reject(f"destination already exists: {dst_raw!r}")

        dst_lexical.parent.mkdir(parents=True, exist_ok=True)
        # Parent creation must not have opened a symlink escape.
        if not self._inside(dst_lexical.resolve(strict=False)):
            raise _Reject(f"destination escapes sandbox: {dst_raw!r}")

        os.rename(src, dst_lexical)
        src_rel, dst_rel = self._rel(src), self._rel(dst_lexical)
        output = f"Renamed {src_rel} -> {dst_rel}"
        data = {"src": src_rel, "dst": dst_rel, "path": dst_rel,
                "old_path": src_rel, "new_path": dst_rel}
        return output, data

    # ------------------------------------------------------------------
    # file_delete  (= move to sandbox/.trash, never a real delete)
    # ------------------------------------------------------------------
    def _do_file_delete(self, params):
        raw = self._pick(params, "path", "file")
        src = self._resolve_for_move(raw)
        rel = self._rel(src)
        if rel == TRASH_DIRNAME or rel.startswith(TRASH_DIRNAME + "/"):
            raise _Reject("path is already in the trash")
        if not os.path.lexists(src):
            raise _Reject(f"file does not exist: {raw!r}")

        trash = self.sandbox / TRASH_DIRNAME
        if trash.is_symlink():
            raise _Reject("trash folder is a symlink; refusing to use it")
        if trash.exists() and not trash.is_dir():
            raise _Reject("trash path exists and is not a directory")
        trash.mkdir(exist_ok=True)
        if not self._inside(trash.resolve(strict=False)):
            raise _Reject("trash folder escapes sandbox")

        dest = trash / src.name
        counter = 1
        while os.path.lexists(dest):
            dest = trash / f"{src.name}.{counter}"
            counter += 1

        shutil.move(str(src), str(dest))
        trash_rel = self._rel(dest)
        output = f"Moved {rel} to trash ({trash_rel}); nothing was deleted"
        data = {"path": rel, "trash_path": trash_rel, "trashed_to": trash_rel}
        return output, data
