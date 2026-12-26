"""Tests for sarix.linux_op.LinuxOperator (Lane 3).

Run from ~/workspace/sarix:  python3 -m unittest discover -s tests -v
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sarix.linux_op import MAX_FIND_RESULTS, MAX_READ_BYTES, LinuxOperator


def act(kind, **params):
    return {"kind": kind, "params": params, "description": f"test {kind}"}


class LinuxOperatorTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.sandbox = base / "sandbox"
        self.outside = base / "outside"
        self.sandbox.mkdir()
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("outside secret", encoding="utf-8")
        self.op = LinuxOperator(self.sandbox)

    def write(self, rel, content="hello"):
        result = self.op.execute(act("file_write", path=rel, content=content))
        self.assertTrue(result["ok"], result)
        return result

    def assert_result_shape(self, result):
        self.assertIn("ok", result)
        self.assertIn("action", result)
        self.assertIn("output", result)
        self.assertIn("data", result)
        self.assertIn("error", result)
        self.assertIsInstance(result["seconds"], float)
        self.assertGreaterEqual(result["seconds"], 0.0)

    # 1. write + read round-trip (incl. nested path creation)
    def test_write_and_read(self):
        self.write("notes/report.txt", "quarterly numbers")
        result = self.op.execute(act("file_read", path="notes/report.txt"))
        self.assert_result_shape(result)
        self.assertTrue(result["ok"], result)
        self.assertIsNone(result["error"])
        self.assertEqual(result["output"], "quarterly numbers")
        self.assertEqual(result["data"]["content"], "quarterly numbers")
        self.assertFalse(result["data"]["truncated"])

    # 2. find by name pattern, recursive, case-insensitive
    def test_file_find_recursive(self):
        self.write("a/Report-2026.txt", "x")
        self.write("a/b/monthly-report.md", "y")
        self.write("a/b/other.txt", "z")
        result = self.op.execute(act("file_find", pattern="report"))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["data"]["count"], 2)
        self.assertEqual(
            sorted(result["data"]["paths"]),
            ["a/Report-2026.txt", "a/b/monthly-report.md"],
        )

    # 3. find honours the 50-result cap
    def test_file_find_max_50(self):
        for i in range(MAX_FIND_RESULTS + 10):
            (self.sandbox / f"item-{i:03d}.txt").write_text("x", encoding="utf-8")
        result = self.op.execute(act("file_find", pattern="item-"))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["data"]["count"], MAX_FIND_RESULTS)
        self.assertTrue(result["data"]["truncated"])

    # 4. list a directory
    def test_file_list(self):
        self.write("docs/one.txt", "1")
        self.write("docs/two.txt", "22")
        result = self.op.execute(act("file_list", path="docs"))
        self.assertTrue(result["ok"], result)
        names = [e["name"] for e in result["data"]["entries"]]
        self.assertEqual(names, ["one.txt", "two.txt"])
        self.assertEqual(result["data"]["count"], 2)
        self.assertEqual(result["data"]["entries"][1]["size"], 2)

    # 5. rename in place (bare new name) and rename into a subfolder
    def test_file_rename(self):
        self.write("draft.txt", "content")
        result = self.op.execute(
            act("file_rename", path="draft.txt", new_name="final.txt"))
        self.assertTrue(result["ok"], result)
        self.assertFalse((self.sandbox / "draft.txt").exists())
        self.assertEqual(
            (self.sandbox / "final.txt").read_text(encoding="utf-8"), "content")

        result = self.op.execute(
            act("file_rename", src="final.txt", dst="archive/final.txt"))
        self.assertTrue(result["ok"], result)
        self.assertTrue((self.sandbox / "archive" / "final.txt").exists())

        # Renaming onto an existing file must refuse, not overwrite.
        self.write("keep.txt", "keep")
        result = self.op.execute(
            act("file_rename", path="keep.txt", new_name="archive/final.txt"))
        self.assertFalse(result["ok"])
        self.assertEqual(
            (self.sandbox / "keep.txt").read_text(encoding="utf-8"), "keep")

    # 6. delete = move into sandbox/.trash, never a real delete
    def test_file_delete_goes_to_trash(self):
        self.write("junk.txt", "bye")
        result = self.op.execute(act("file_delete", path="junk.txt"))
        self.assertTrue(result["ok"], result)
        self.assertFalse((self.sandbox / "junk.txt").exists())
        trashed = self.sandbox / ".trash" / "junk.txt"
        self.assertTrue(trashed.exists())
        self.assertEqual(trashed.read_text(encoding="utf-8"), "bye")
        self.assertEqual(result["data"]["trash_path"], ".trash/junk.txt")

        # Second delete of a same-named file must not clobber the first.
        self.write("junk.txt", "bye again")
        result = self.op.execute(act("file_delete", path="junk.txt"))
        self.assertTrue(result["ok"], result)
        self.assertEqual(trashed.read_text(encoding="utf-8"), "bye")
        self.assertTrue((self.sandbox / ".trash" / "junk.txt.1").exists())

    # 7. jail: ../ escape rejected for read/write/delete
    def test_jail_dotdot_escape_rejected(self):
        for kind, params in (
            ("file_read", {"path": "../outside/secret.txt"}),
            ("file_write", {"path": "../outside/pwned.txt", "content": "x"}),
            ("file_delete", {"path": "../outside/secret.txt"}),
            ("file_list", {"path": ".."}),
        ):
            result = self.op.execute(act(kind, **params))
            self.assert_result_shape(result)
            self.assertFalse(result["ok"], (kind, result))
            self.assertTrue(result["error"])
        self.assertEqual(
            (self.outside / "secret.txt").read_text(encoding="utf-8"),
            "outside secret")
        self.assertFalse((self.outside / "pwned.txt").exists())

    # 8. jail: absolute path outside sandbox rejected
    def test_jail_absolute_outside_rejected(self):
        result = self.op.execute(
            act("file_read", path=str(self.outside / "secret.txt")))
        self.assertFalse(result["ok"], result)
        result = self.op.execute(act(
            "file_write", path=str(self.outside / "pwned.txt"), content="x"))
        self.assertFalse(result["ok"], result)
        self.assertFalse((self.outside / "pwned.txt").exists())
        # Absolute path INSIDE the sandbox is fine.
        self.write("inside.txt", "ok")
        result = self.op.execute(
            act("file_read", path=str(self.sandbox / "inside.txt")))
        self.assertTrue(result["ok"], result)

    # 9. jail: symlink escape rejected (file link and dir link)
    def test_symlink_escape_rejected(self):
        os.symlink(self.outside / "secret.txt", self.sandbox / "link.txt")
        os.symlink(self.outside, self.sandbox / "linkdir")

        for kind, params in (
            ("file_read", {"path": "link.txt"}),
            ("file_write", {"path": "link.txt", "content": "pwned"}),
            ("file_write", {"path": "linkdir/pwned.txt", "content": "x"}),
            ("file_read", {"path": "linkdir/secret.txt"}),
            ("file_delete", {"path": "link.txt"}),
            ("file_rename", {"path": "link.txt", "new_name": "moved.txt"}),
        ):
            result = self.op.execute(act(kind, **params))
            self.assertFalse(result["ok"], (kind, params, result))

        self.assertEqual(
            (self.outside / "secret.txt").read_text(encoding="utf-8"),
            "outside secret")
        self.assertFalse((self.outside / "pwned.txt").exists())
        # Find must not surface the escaping symlink either.
        result = self.op.execute(act("file_find", pattern="link"))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["data"]["count"], 0)

    # 10. nonexistent file -> clean error, no exception
    def test_nonexistent_file_error(self):
        for kind, params in (
            ("file_read", {"path": "nope.txt"}),
            ("file_delete", {"path": "nope.txt"}),
            ("file_list", {"path": "nope-dir"}),
            ("file_rename", {"path": "nope.txt", "new_name": "x.txt"}),
        ):
            result = self.op.execute(act(kind, **params))
            self.assert_result_shape(result)
            self.assertFalse(result["ok"], (kind, result))
            self.assertIn("does not exist", result["error"])

    # 11. read cap: >100 KiB file is truncated and flagged
    def test_file_read_truncates_at_100kb(self):
        big = "a" * (MAX_READ_BYTES + 5000)
        (self.sandbox / "big.txt").write_text(big, encoding="utf-8")
        result = self.op.execute(act("file_read", path="big.txt"))
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["data"]["truncated"])
        self.assertEqual(result["data"]["bytes_read"], MAX_READ_BYTES)
        self.assertEqual(len(result["data"]["content"]), MAX_READ_BYTES)
        self.assertEqual(result["data"]["size"], MAX_READ_BYTES + 5000)

    # 12. unknown kind / bad params -> ok=False, seconds still present
    def test_unknown_kind_and_bad_params(self):
        result = self.op.execute(act("pay", amount=100))
        self.assert_result_shape(result)
        self.assertFalse(result["ok"])
        result = self.op.execute({"kind": "file_read", "params": {},
                                  "description": "missing path"})
        self.assertFalse(result["ok"])
        result = self.op.execute("not-a-dict")
        self.assert_result_shape(result)
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()
