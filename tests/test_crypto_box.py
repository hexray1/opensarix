"""Wave 3 Lane 4 tests: sarix.crypto_box (unittest, stdlib, offline).

Covers: seal/open roundtrip (empty, unicode, multi-block), wrong key
fail, tamper fail (ciphertext / MAC / nonce / salt / iterations /
header), AAD binding, nonce+salt uniqueness per seal, BoxKV roundtrip,
Wave 2 CryptoStore -> BoxKV migration (old file untouched, overwrite
refused, wrong passphrase writes nothing), and the signed audit anchor
(sign+verify, growth ok, wrong passphrase, forged/edited anchor,
truncation, full history rewrite with recomputed chain, broken-chain
sign refusal).
"""

import copy
import json
import os
import pathlib
import stat
import tempfile
import unittest

from sarix.audit import AuditLog, GENESIS_HASH
from sarix.crypto_box import (
    BoxAuthenticationError,
    BoxKV,
    CryptoBoxError,
    backend_info,
    migrate_crypto_store,
    open_from_bytes,
    open_sealed,
    seal,
    seal_to_bytes,
    sign_audit_anchor,
    verify_signed_audit_anchor,
)
from sarix.crypto_store import CryptoStore

PASSPHRASE = "test-passphrase-lambi-wali-123"
WRONG = "galat-passphrase-yeh-wali-456"
ITER = 20_000  # test speed only; production default is 600_000


def _flip_b64(text):
    return ("A" if text[0] != "A" else "B") + text[1:]


class TestSealOpen(unittest.TestCase):
    def test_roundtrip_various_sizes(self):
        for plaintext in (b"", b"x", b"hello Sarix",
                          "नमस्ते 🔐 Sarix".encode("utf-8"),
                          os.urandom(10_000)):  # multi-block keystream
            envelope = seal(plaintext, PASSPHRASE, iterations=ITER)
            self.assertEqual(open_sealed(envelope, PASSPHRASE), plaintext)

    def test_roundtrip_bytes_form(self):
        blob = seal_to_bytes(b"gupt-data", PASSPHRASE, iterations=ITER)
        self.assertNotIn(b"gupt-data", blob)
        self.assertNotIn(PASSPHRASE.encode(), blob)
        self.assertEqual(open_from_bytes(blob, PASSPHRASE), b"gupt-data")

    def test_envelope_names_construction_honestly(self):
        envelope = seal(b"data", PASSPHRASE, iterations=ITER)
        self.assertEqual(envelope["format"], "sarix-crypto-box")
        self.assertIn("NOT AES", envelope["cipher"]["name"])
        self.assertEqual(envelope["kdf"]["name"], "PBKDF2-HMAC-SHA256")

    def test_wrong_key_fails(self):
        envelope = seal(b"gupt", PASSPHRASE, iterations=ITER)
        with self.assertRaises(BoxAuthenticationError):
            open_sealed(envelope, WRONG)

    def test_short_passphrase_refused(self):
        with self.assertRaises(CryptoBoxError):
            seal(b"data", "chhota", iterations=ITER)

    def test_nonce_and_salt_unique_every_seal(self):
        nonces, salts, ciphertexts = set(), set(), set()
        for _ in range(50):
            envelope = seal(b"same-plaintext", PASSPHRASE, iterations=1_000)
            nonces.add(envelope["cipher"]["nonce"])
            salts.add(envelope["kdf"]["salt"])
            ciphertexts.add(envelope["ciphertext"])
        self.assertEqual(len(nonces), 50)
        self.assertEqual(len(salts), 50)
        self.assertEqual(len(ciphertexts), 50)

    def test_aad_binding(self):
        envelope = seal(b"data", PASSPHRASE, aad=b"context-a",
                        iterations=ITER)
        self.assertEqual(
            open_sealed(envelope, PASSPHRASE, aad=b"context-a"), b"data")
        with self.assertRaises(BoxAuthenticationError):
            open_sealed(envelope, PASSPHRASE, aad=b"context-b")
        with self.assertRaises(BoxAuthenticationError):
            open_sealed(envelope, PASSPHRASE)  # aad missing = mismatch


class TestTamper(unittest.TestCase):
    def setUp(self):
        self.envelope = seal(b"gupt-data-123", PASSPHRASE, iterations=ITER)

    def _tamper(self, mutate):
        envelope = copy.deepcopy(self.envelope)
        mutate(envelope)
        with self.assertRaises(BoxAuthenticationError):
            open_sealed(envelope, PASSPHRASE)

    def test_tampered_ciphertext(self):
        self._tamper(lambda e: e.update(ciphertext=_flip_b64(e["ciphertext"])))

    def test_tampered_mac(self):
        self._tamper(lambda e: e.update(mac=_flip_b64(e["mac"])))

    def test_tampered_nonce(self):
        self._tamper(lambda e: e["cipher"].update(
            nonce=_flip_b64(e["cipher"]["nonce"])))

    def test_tampered_salt(self):
        self._tamper(lambda e: e["kdf"].update(salt=_flip_b64(e["kdf"]["salt"])))

    def test_tampered_iterations(self):
        self._tamper(lambda e: e["kdf"].update(iterations=ITER + 1))

    def test_tampered_cipher_name(self):
        self._tamper(lambda e: e["cipher"].update(name="AES-256-GCM"))

    def test_huge_iterations_refused_not_dos(self):
        self._tamper(lambda e: e["kdf"].update(iterations=10 ** 12))

    def test_corrupt_bytes(self):
        with self.assertRaises(BoxAuthenticationError):
            open_from_bytes(b"yeh json hi nahi hai", PASSPHRASE)
        with self.assertRaises(BoxAuthenticationError):
            open_sealed({"format": "sarix-crypto-box"}, PASSPHRASE)
        with self.assertRaises(BoxAuthenticationError):
            open_sealed("not-a-dict", PASSPHRASE)


class TestBoxKVAndMigration(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.old_path = os.path.join(self._tmp.name, "old.sarix")
        self.new_path = os.path.join(self._tmp.name, "new.sarix")

    def tearDown(self):
        self._tmp.cleanup()

    def test_boxkv_roundtrip_and_permissions(self):
        store = BoxKV(self.new_path, PASSPHRASE, iterations=ITER)
        store.put("user_name", "Sir")
        store.put("prefs", {"lang": "hinglish", "n": 3})
        reopened = BoxKV(self.new_path, PASSPHRASE, iterations=ITER)
        self.assertEqual(reopened.get("user_name"), "Sir")
        self.assertEqual(reopened.get("prefs"), {"lang": "hinglish", "n": 3})
        self.assertEqual(reopened.keys(), ["prefs", "user_name"])
        self.assertTrue(reopened.delete("prefs"))
        self.assertFalse(reopened.delete("prefs"))
        self.assertEqual(
            stat.S_IMODE(os.stat(self.new_path).st_mode), 0o600)
        raw = pathlib.Path(self.new_path).read_bytes()
        self.assertNotIn(b"user_name", raw)
        self.assertNotIn(PASSPHRASE.encode(), raw)
        self.assertNotIn(PASSPHRASE, repr(reopened))
        with self.assertRaises(BoxAuthenticationError):
            BoxKV(self.new_path, WRONG, iterations=ITER)

    def test_migrate_wave2_store(self):
        old = CryptoStore(self.old_path, passphrase=PASSPHRASE,
                          iterations=ITER)
        old.put("note", {"text": "hello"})
        old.put("unicode", "नमस्ते 🔐")
        old.put("number", 42)
        old_bytes_before = pathlib.Path(self.old_path).read_bytes()

        result = migrate_crypto_store(self.old_path, self.new_path,
                                      PASSPHRASE, iterations=ITER)
        self.assertEqual(result["migrated_keys"], 3)

        migrated = BoxKV(self.new_path, PASSPHRASE, iterations=ITER)
        self.assertEqual(migrated.get("note"), {"text": "hello"})
        self.assertEqual(migrated.get("unicode"), "नमस्ते 🔐")
        self.assertEqual(migrated.get("number"), 42)
        # Old file untouched -- deletion is caller's explicit decision.
        self.assertEqual(pathlib.Path(self.old_path).read_bytes(),
                         old_bytes_before)
        self.assertEqual(
            CryptoStore(self.old_path, passphrase=PASSPHRASE).get("number"),
            42)

    def test_migrate_with_new_passphrase(self):
        CryptoStore(self.old_path, passphrase=PASSPHRASE,
                    iterations=ITER).put("k", "v")
        migrate_crypto_store(self.old_path, self.new_path, PASSPHRASE,
                             new_passphrase=WRONG, iterations=ITER)
        self.assertEqual(
            BoxKV(self.new_path, WRONG, iterations=ITER).get("k"), "v")
        with self.assertRaises(BoxAuthenticationError):
            BoxKV(self.new_path, PASSPHRASE, iterations=ITER)

    def test_migrate_refuses_overwrite_and_wrong_passphrase(self):
        CryptoStore(self.old_path, passphrase=PASSPHRASE,
                    iterations=ITER).put("k", "v")
        pathlib.Path(self.new_path).write_bytes(b"existing")
        with self.assertRaises(CryptoBoxError):
            migrate_crypto_store(self.old_path, self.new_path, PASSPHRASE,
                                 iterations=ITER)
        os.remove(self.new_path)
        with self.assertRaises(Exception):  # old store auth error
            migrate_crypto_store(self.old_path, self.new_path, WRONG,
                                 iterations=ITER)
        self.assertFalse(os.path.exists(self.new_path))


class TestSignedAuditAnchor(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.audit_path = os.path.join(self._tmp.name, "audit.log")
        self.anchor_path = os.path.join(self._tmp.name, "anchor.json")
        self.log = AuditLog(self.audit_path)
        for i in range(3):
            self.log.append({"event": "task", "n": i})

    def tearDown(self):
        self._tmp.cleanup()

    def sign(self):
        return sign_audit_anchor(self.audit_path, PASSPHRASE,
                                 anchor_path=self.anchor_path,
                                 iterations=ITER)

    def test_sign_and_verify_ok(self):
        anchor = self.sign()
        self.assertEqual(anchor["format"], "sarix-signed-audit-anchor")
        self.assertEqual(anchor["count"], 3)
        self.assertEqual(len(anchor["head"]), 64)
        self.assertIn("signature", anchor)
        self.assertEqual(
            stat.S_IMODE(os.stat(self.anchor_path).st_mode), 0o600)
        result = verify_signed_audit_anchor(self.audit_path, anchor,
                                            PASSPHRASE)
        self.assertTrue(result["ok"], result)
        self.assertIsNone(result["reason"])
        # Verify straight from the anchor file too.
        self.assertTrue(verify_signed_audit_anchor(
            self.audit_path, self.anchor_path, PASSPHRASE)["ok"])

    def test_verify_still_ok_after_log_grows(self):
        anchor = self.sign()
        self.log.append({"event": "task", "n": 3})
        self.log.append({"event": "task", "n": 4})
        result = verify_signed_audit_anchor(self.audit_path, anchor,
                                            PASSPHRASE)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["count"], 5)
        self.assertEqual(result["anchored_count"], 3)

    def test_empty_log_anchor_is_genesis(self):
        empty = os.path.join(self._tmp.name, "empty.log")
        anchor = sign_audit_anchor(empty, PASSPHRASE, iterations=ITER)
        self.assertEqual(anchor["count"], 0)
        self.assertEqual(anchor["head"], GENESIS_HASH)
        self.assertTrue(verify_signed_audit_anchor(
            empty, anchor, PASSPHRASE)["ok"])

    def test_wrong_passphrase_fails_signature(self):
        anchor = self.sign()
        result = verify_signed_audit_anchor(self.audit_path, anchor, WRONG)
        self.assertFalse(result["ok"])
        self.assertIn("signature", result["reason"])

    def test_edited_anchor_forgery_detected(self):
        # Attacker edits count/head/timestamp to match a rewritten log:
        # without the passphrase the signature cannot be fixed.
        anchor = self.sign()
        for field, value in (("count", 99), ("head", "a" * 64),
                             ("timestamp", "2030-01-01T00:00:00+00:00")):
            forged = dict(anchor, **{field: value})
            result = verify_signed_audit_anchor(self.audit_path, forged,
                                                PASSPHRASE)
            self.assertFalse(result["ok"], field)
            self.assertIn("signature", result["reason"], field)
        forged = dict(anchor, signature=_flip_b64(anchor["signature"]))
        self.assertFalse(verify_signed_audit_anchor(
            self.audit_path, forged, PASSPHRASE)["ok"])

    def test_history_rewrite_detected(self):
        # Attacker rewrites history + recomputes a self-consistent
        # chain: chain verify() alone passes, signed anchor must catch.
        anchor = self.sign()
        os.remove(self.audit_path)
        attacker = AuditLog(self.audit_path)
        for i in range(3):
            attacker.append({"event": "task", "n": 100 + i})
        self.assertTrue(AuditLog(self.audit_path).verify()["ok"])
        result = verify_signed_audit_anchor(self.audit_path, anchor,
                                            PASSPHRASE)
        self.assertFalse(result["ok"])
        self.assertIn("mismatch", result["reason"])

    def test_truncation_detected(self):
        anchor = self.sign()
        lines = pathlib.Path(self.audit_path).read_text(
            encoding="utf-8").splitlines()
        pathlib.Path(self.audit_path).write_text(
            "\n".join(lines[:2]) + "\n", encoding="utf-8")
        result = verify_signed_audit_anchor(self.audit_path, anchor,
                                            PASSPHRASE)
        self.assertFalse(result["ok"])
        self.assertIn("truncated", result["reason"])

    def test_tampered_entry_detected(self):
        anchor = self.sign()
        lines = pathlib.Path(self.audit_path).read_text(
            encoding="utf-8").splitlines()
        entry = json.loads(lines[1])
        entry["event"]["n"] = 999
        lines[1] = json.dumps(entry)
        pathlib.Path(self.audit_path).write_text(
            "\n".join(lines) + "\n", encoding="utf-8")
        result = verify_signed_audit_anchor(self.audit_path, anchor,
                                            PASSPHRASE)
        self.assertFalse(result["ok"])
        self.assertIn("broken", result["reason"])

    def test_sign_refuses_broken_chain(self):
        lines = pathlib.Path(self.audit_path).read_text(
            encoding="utf-8").splitlines()
        entry = json.loads(lines[0])
        entry["event"]["n"] = 999
        lines[0] = json.dumps(entry)
        pathlib.Path(self.audit_path).write_text(
            "\n".join(lines) + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            sign_audit_anchor(self.audit_path, PASSPHRASE, iterations=ITER)

    def test_malformed_anchor_refused(self):
        with self.assertRaises(ValueError):
            verify_signed_audit_anchor(self.audit_path, {"count": "teen"},
                                       PASSPHRASE)


class TestBackendInfo(unittest.TestCase):
    def test_backend_info_honest(self):
        info = backend_info()
        self.assertIn("NOT AES", info["construction"])
        self.assertFalse(info["using_aead_library"])
        self.assertEqual(set(info["aead_libraries_available"]),
                         {"cryptography", "nacl", "Crypto"})


if __name__ == "__main__":
    unittest.main()
