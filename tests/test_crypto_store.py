"""Wave 2 Lane 6 tests: sarix.crypto_store (unittest, stdlib, offline).

Covers: roundtrip + persistence, wrong key fail, tamper fail
(ciphertext / header / MAC), key sources (env var, 0o600 key file,
loose key file refused, no key refused), plaintext not on disk,
and the audit external anchor (export, verify, growth, truncation,
full-rewrite detection, broken-chain export refusal).
"""

import json
import os
import pathlib
import stat
import tempfile
import unittest
from unittest import mock

from sarix.audit import AuditLog, GENESIS_HASH
from sarix.crypto_store import (
    AuthenticationError,
    CryptoStore,
    KeyFilePermissionError,
    KeyNotConfiguredError,
    create_key_file,
    export_audit_anchor,
    verify_audit_anchor,
)

PASSPHRASE = "test-passphrase-lambi-wali-123"
WRONG = "galat-passphrase-yeh-wali-456"
ITER = 20_000  # test speed only; production default is 600_000


class CryptoStoreTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self._tmp.name, "store.sarix")

    def tearDown(self):
        self._tmp.cleanup()

    def open_store(self, passphrase=PASSPHRASE):
        return CryptoStore(self.path, passphrase=passphrase, iterations=ITER)


class TestRoundtrip(CryptoStoreTestCase):
    def test_roundtrip_and_persistence(self):
        store = self.open_store()
        store.put("user_name", "Sir")
        store.put("prefs", {"lang": "hinglish", "n": 3, "flags": [True, None]})
        store.put("unicode", "नमस्ते 🔐 Sarix")
        store.put("number", 42)

        reopened = self.open_store()
        self.assertEqual(reopened.get("user_name"), "Sir")
        self.assertEqual(reopened.get("prefs"),
                         {"lang": "hinglish", "n": 3, "flags": [True, None]})
        self.assertEqual(reopened.get("unicode"), "नमस्ते 🔐 Sarix")
        self.assertEqual(reopened.get("number"), 42)
        self.assertEqual(reopened.keys(),
                         ["number", "prefs", "unicode", "user_name"])
        self.assertEqual(len(reopened), 4)
        self.assertIn("prefs", reopened)

    def test_get_default_delete_overwrite(self):
        store = self.open_store()
        self.assertIsNone(store.get("nahi_hai"))
        self.assertEqual(store.get("nahi_hai", "fallback"), "fallback")
        store.put("city", "Chirang")
        store.put("city", "Assam")
        self.assertEqual(store.get("city"), "Assam")
        self.assertTrue(store.delete("city"))
        self.assertFalse(store.delete("city"))
        self.assertIsNone(self.open_store().get("city"))

    def test_plaintext_and_key_names_not_on_disk(self):
        store = self.open_store()
        store.put("mera_rahasya_key", "bilkul-gupt-value-xyz")
        raw = pathlib.Path(self.path).read_bytes()
        self.assertNotIn(b"mera_rahasya_key", raw)
        self.assertNotIn(b"bilkul-gupt-value-xyz", raw)
        self.assertNotIn(PASSPHRASE.encode(), raw)

    def test_store_file_permissions_0600(self):
        self.open_store().put("k", "v")
        mode = stat.S_IMODE(os.stat(self.path).st_mode)
        self.assertEqual(mode, 0o600)

    def test_repr_never_contains_key(self):
        store = self.open_store()
        store.put("k", "v")
        self.assertNotIn(PASSPHRASE, repr(store))

    def test_non_json_value_refused_without_mutating(self):
        store = self.open_store()
        store.put("ok", 1)
        with self.assertRaises(TypeError):
            store.put("bad", object())
        self.assertEqual(self.open_store().keys(), ["ok"])


class TestWrongKeyAndTamper(CryptoStoreTestCase):
    def setUp(self):
        super().setUp()
        self.open_store().put("rahasya", "gupt-data")
        with open(self.path, "rb") as fh:
            self.original = fh.read()

    def _tamper(self, mutate):
        envelope = json.loads(self.original.decode("utf-8"))
        mutate(envelope)
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(envelope, fh)

    @staticmethod
    def _flip_b64(text):
        return ("A" if text[0] != "A" else "B") + text[1:]

    def test_wrong_key_fails(self):
        with self.assertRaises(AuthenticationError):
            self.open_store(passphrase=WRONG)

    def test_tampered_ciphertext_fails(self):
        self._tamper(lambda e: e.update(
            ciphertext=self._flip_b64(e["ciphertext"])))
        with self.assertRaises(AuthenticationError):
            self.open_store()

    def test_tampered_mac_fails(self):
        self._tamper(lambda e: e.update(mac=self._flip_b64(e["mac"])))
        with self.assertRaises(AuthenticationError):
            self.open_store()

    def test_tampered_header_nonce_fails(self):
        self._tamper(lambda e: e["cipher"].update(
            nonce=self._flip_b64(e["cipher"]["nonce"])))
        with self.assertRaises(AuthenticationError):
            self.open_store()

    def test_tampered_kdf_iterations_fails(self):
        self._tamper(lambda e: e["kdf"].update(iterations=ITER + 1))
        with self.assertRaises(AuthenticationError):
            self.open_store()

    def test_corrupt_file_fails(self):
        with open(self.path, "wb") as fh:
            fh.write(b"yeh json hi nahi hai")
        with self.assertRaises(AuthenticationError):
            self.open_store()


class TestKeySources(CryptoStoreTestCase):
    def test_env_var_key(self):
        with mock.patch.dict(os.environ,
                             {"SARIX_STORE_PASSPHRASE": PASSPHRASE}):
            store = CryptoStore(self.path, iterations=ITER)
            store.put("k", "env-se")
            self.assertEqual(
                CryptoStore(self.path, iterations=ITER).get("k"), "env-se")

    def test_no_key_configured_refused(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(KeyNotConfiguredError):
                CryptoStore(self.path, iterations=ITER)

    def test_short_passphrase_refused(self):
        with self.assertRaises(Exception):
            CryptoStore(self.path, passphrase="chhota", iterations=ITER)

    def test_create_key_file_and_use_it(self):
        key_path = os.path.join(self._tmp.name, "key")
        create_key_file(key_path)
        self.assertEqual(stat.S_IMODE(os.stat(key_path).st_mode), 0o600)
        store = CryptoStore(self.path, key_file=key_path, iterations=ITER)
        store.put("k", "keyfile-se")
        reopened = CryptoStore(self.path, key_file=key_path, iterations=ITER)
        self.assertEqual(reopened.get("k"), "keyfile-se")
        # Existing key file must never be silently overwritten.
        with self.assertRaises(FileExistsError):
            create_key_file(key_path)

    def test_loose_key_file_refused(self):
        key_path = os.path.join(self._tmp.name, "loose-key")
        with open(key_path, "w", encoding="utf-8") as fh:
            fh.write(PASSPHRASE + "\n")
        os.chmod(key_path, 0o644)
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(KeyFilePermissionError):
                CryptoStore(self.path, key_file=key_path, iterations=ITER)


class TestAuditAnchor(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.audit_path = os.path.join(self._tmp.name, "audit.log")
        self.anchor_path = os.path.join(self._tmp.name, "anchor.json")
        self.log = AuditLog(self.audit_path)
        for i in range(3):
            self.log.append({"event": "task", "n": i})

    def tearDown(self):
        self._tmp.cleanup()

    def test_export_fields_and_verify_ok(self):
        anchor = export_audit_anchor(self.audit_path, self.anchor_path)
        self.assertEqual(anchor["count"], 3)
        self.assertEqual(len(anchor["head"]), 64)
        self.assertIn("timestamp", anchor)
        self.assertEqual(stat.S_IMODE(os.stat(self.anchor_path).st_mode), 0o600)
        result = verify_audit_anchor(self.audit_path, anchor)
        self.assertTrue(result["ok"], result)
        self.assertIsNone(result["reason"])
        # Anchor can also be verified straight from its file.
        self.assertTrue(
            verify_audit_anchor(self.audit_path, self.anchor_path)["ok"])

    def test_verify_still_ok_after_log_grows(self):
        anchor = export_audit_anchor(self.audit_path)
        self.log.append({"event": "task", "n": 3})
        self.log.append({"event": "task", "n": 4})
        result = verify_audit_anchor(self.audit_path, anchor)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["count"], 5)
        self.assertEqual(result["anchored_count"], 3)

    def test_empty_log_anchor_is_genesis(self):
        empty = os.path.join(self._tmp.name, "empty.log")
        anchor = export_audit_anchor(empty)
        self.assertEqual(anchor["count"], 0)
        self.assertEqual(anchor["head"], GENESIS_HASH)
        self.assertTrue(verify_audit_anchor(empty, anchor)["ok"])

    def test_truncation_detected(self):
        anchor = export_audit_anchor(self.audit_path)
        lines = pathlib.Path(self.audit_path).read_text(encoding="utf-8").splitlines()
        with open(self.audit_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines[:2]) + "\n")
        result = verify_audit_anchor(self.audit_path, anchor)
        self.assertFalse(result["ok"])
        self.assertIn("truncated", result["reason"])

    def test_full_rewrite_with_recomputed_chain_detected(self):
        # Attacker rewrites history and recomputes a self-consistent
        # chain: chain verify() alone passes, the anchor must catch it.
        anchor = export_audit_anchor(self.audit_path)
        os.remove(self.audit_path)
        attacker = AuditLog(self.audit_path)
        for i in range(3):
            attacker.append({"event": "task", "n": 100 + i})
        self.assertTrue(AuditLog(self.audit_path).verify()["ok"])
        result = verify_audit_anchor(self.audit_path, anchor)
        self.assertFalse(result["ok"])
        self.assertIn("mismatch", result["reason"])

    def test_tampered_entry_detected(self):
        anchor = export_audit_anchor(self.audit_path)
        lines = pathlib.Path(self.audit_path).read_text(encoding="utf-8").splitlines()
        entry = json.loads(lines[1])
        entry["event"]["n"] = 999
        lines[1] = json.dumps(entry)
        with open(self.audit_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        result = verify_audit_anchor(self.audit_path, anchor)
        self.assertFalse(result["ok"])
        self.assertIn("broken", result["reason"])

    def test_export_refuses_broken_chain(self):
        lines = pathlib.Path(self.audit_path).read_text(encoding="utf-8").splitlines()
        entry = json.loads(lines[0])
        entry["event"]["n"] = 999
        lines[0] = json.dumps(entry)
        with open(self.audit_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        with self.assertRaises(ValueError):
            export_audit_anchor(self.audit_path)

    def test_malformed_anchor_refused(self):
        with self.assertRaises(ValueError):
            verify_audit_anchor(self.audit_path, {"count": "teen"})


if __name__ == "__main__":
    unittest.main()
