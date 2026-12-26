"""Capability token tests: signed, time-bound, scope-bound, single-use.

Run from repo root:  python3 -m unittest tests.test_capability -v
"""

import base64
import hashlib
import hmac
import os
import unittest
from unittest import mock

from sarix import capability
from sarix.capability import (
    CapabilityError,
    CapabilityExpiredError,
    CapabilityGate,
    CapabilityMissingError,
    CapabilityReplayError,
    CapabilityScopeError,
    CapabilitySignatureError,
)

SECRET = "test-secret-" + "x" * 40          # >= 32 bytes, test-only
OTHER_SECRET = "other-secret-" + "y" * 40
NOW = 1_800_000_000.0                       # fixed clock for determinism


def make_gate(secret=SECRET):
    return CapabilityGate(secret, clock=lambda: NOW)


class TestIssueAndVerify(unittest.TestCase):
    def setUp(self):
        self.gate = make_gate()

    def test_sahi_token_pass_and_claims(self):
        token = self.gate.issue("file_delete", "/home/user/docs/*.txt",
                                ttl_seconds=300, subject="sir")
        claims = self.gate.verify(token, "file_delete",
                                  "/home/user/docs/report.txt")
        self.assertEqual(claims["kind"], "file_delete")
        self.assertEqual(claims["target"], "/home/user/docs/*.txt")
        self.assertEqual(claims["sub"], "sir")
        self.assertEqual(claims["iat"], int(NOW))
        self.assertEqual(claims["exp"], int(NOW) + 300)
        self.assertTrue(claims["nonce"])

    def test_token_shape_and_hmac_sha256_signature(self):
        token = self.gate.issue("mail_send", "friend@example.com")
        version, payload_segment, signature_segment = token.split(".")
        self.assertEqual(version, "v1")
        # Independently recompute: signature must be HMAC-SHA256 over the
        # domain prefix + payload segment, keyed by the secret.
        expected = hmac.new(
            SECRET.encode("utf-8"),
            b"sarix-capability/v1\x00" + payload_segment.encode("ascii"),
            hashlib.sha256).digest()
        presented = base64.urlsafe_b64decode(
            signature_segment + "=" * (-len(signature_segment) % 4))
        self.assertTrue(hmac.compare_digest(expected, presented))
        self.assertNotIn(SECRET, token)

    def test_kind_normalised_case_insensitive(self):
        token = self.gate.issue("File_Delete", "/tmp/a.txt")
        claims = self.gate.verify(token, "FILE_DELETE", "/tmp/a.txt")
        self.assertEqual(claims["kind"], "file_delete")

    def test_two_tokens_same_scope_distinct_and_both_usable_once(self):
        t1 = self.gate.issue("file_read", "/tmp/a.txt")
        t2 = self.gate.issue("file_read", "/tmp/a.txt")
        self.assertNotEqual(t1, t2)  # fresh nonce each time
        self.gate.verify(t1, "file_read", "/tmp/a.txt")
        self.gate.verify(t2, "file_read", "/tmp/a.txt")


class TestExpiry(unittest.TestCase):
    def setUp(self):
        self.gate = make_gate()

    def test_expired_token_fails(self):
        token = self.gate.issue("file_delete", "/tmp/a.txt", ttl_seconds=60)
        with self.assertRaises(CapabilityExpiredError):
            self.gate.verify(token, "file_delete", "/tmp/a.txt",
                             now=NOW + 61)

    def test_token_dead_exactly_at_expiry(self):
        token = self.gate.issue("file_delete", "/tmp/a.txt", ttl_seconds=60)
        with self.assertRaises(CapabilityExpiredError):
            self.gate.verify(token, "file_delete", "/tmp/a.txt",
                             now=NOW + 60)

    def test_token_alive_one_second_before_expiry(self):
        token = self.gate.issue("file_delete", "/tmp/a.txt", ttl_seconds=60)
        claims = self.gate.verify(token, "file_delete", "/tmp/a.txt",
                                  now=NOW + 59)
        self.assertEqual(claims["kind"], "file_delete")

    def test_not_yet_valid_token_fails(self):
        token = self.gate.issue("file_delete", "/tmp/a.txt", now=NOW + 3600)
        with self.assertRaises(CapabilityExpiredError):
            self.gate.verify(token, "file_delete", "/tmp/a.txt", now=NOW)

    def test_ttl_bounds_enforced_at_issue(self):
        for bad_ttl in (0, -5, capability.MAX_TTL_SECONDS + 1, "300", True):
            with self.subTest(ttl=bad_ttl):
                with self.assertRaises(CapabilityError):
                    self.gate.issue("file_read", "/tmp/a.txt",
                                    ttl_seconds=bad_ttl)


class TestTamperAndWrongSecret(unittest.TestCase):
    def setUp(self):
        self.gate = make_gate()
        self.token = self.gate.issue("file_delete", "/tmp/a.txt")

    def test_tampered_payload_fails(self):
        version, payload, signature = self.token.split(".")
        flipped = ("A" if payload[0] != "A" else "B") + payload[1:]
        with self.assertRaises(CapabilitySignatureError):
            self.gate.verify(f"{version}.{flipped}.{signature}",
                             "file_delete", "/tmp/a.txt")

    def test_tampered_signature_fails(self):
        version, payload, signature = self.token.split(".")
        flipped = ("A" if signature[0] != "A" else "B") + signature[1:]
        with self.assertRaises(CapabilitySignatureError):
            self.gate.verify(f"{version}.{payload}.{flipped}",
                             "file_delete", "/tmp/a.txt")

    def test_wrong_secret_fails(self):
        other = make_gate(OTHER_SECRET)
        with self.assertRaises(CapabilitySignatureError):
            other.verify(self.token, "file_delete", "/tmp/a.txt")

    def test_malformed_tokens_fail_closed(self):
        for bad in ("", "   ", "not-a-token", "v1.only.two",
                    "v2." + self.token.split(".", 1)[1],
                    "v1.!!!.???", "v1." + "A" * 10 + "." + "B" * 10,
                    42, b"bytes-token"):
            with self.subTest(token=repr(bad)):
                with self.assertRaises(CapabilityError):
                    self.gate.verify(bad, "file_delete", "/tmp/a.txt")

    def test_missing_token_is_its_own_error(self):
        for missing in (None, "", "   "):
            with self.subTest(token=repr(missing)):
                with self.assertRaises(CapabilityMissingError):
                    self.gate.verify(missing, "file_delete", "/tmp/a.txt")


class TestScope(unittest.TestCase):
    def setUp(self):
        self.gate = make_gate()

    def test_wrong_kind_fails(self):
        token = self.gate.issue("file_read", "/tmp/a.txt")
        with self.assertRaises(CapabilityScopeError):
            self.gate.verify(token, "file_delete", "/tmp/a.txt")

    def test_wrong_target_fails(self):
        token = self.gate.issue("file_delete", "/tmp/a.txt")
        with self.assertRaises(CapabilityScopeError):
            self.gate.verify(token, "file_delete", "/tmp/b.txt")

    def test_star_does_not_cross_path_separator(self):
        token = self.gate.issue("file_delete", "/home/user/docs/*.txt")
        with self.assertRaises(CapabilityScopeError):
            self.gate.verify(token, "file_delete",
                             "/home/user/docs/sub/report.txt")
        # The failed attempt did not burn the token: in-scope use works.
        self.gate.verify(token, "file_delete", "/home/user/docs/report.txt")

    def test_double_star_crosses_path_separator(self):
        token = self.gate.issue("file_delete", "/home/user/docs/**")
        self.gate.verify(token, "file_delete",
                         "/home/user/docs/sub/deep/report.txt")

    def test_question_mark_and_character_class(self):
        token = self.gate.issue("file_read", "/tmp/report-?.txt")
        self.gate.verify(token, "file_read", "/tmp/report-7.txt")
        token = self.gate.issue("file_read", "/tmp/[ab].txt")
        with self.assertRaises(CapabilityScopeError):
            self.gate.verify(token, "file_read", "/tmp/c.txt")

    def test_issue_rejects_empty_kind_or_target(self):
        for kind, target in (("", "/tmp/a"), ("file_read", ""),
                             ("bad kind!", "/tmp/a"), (None, "/tmp/a"),
                             ("file_read", None)):
            with self.subTest(kind=kind, target=target):
                with self.assertRaises(CapabilityError):
                    self.gate.issue(kind, target)


class TestReplay(unittest.TestCase):
    def setUp(self):
        self.gate = make_gate()

    def test_replay_fails_second_use(self):
        token = self.gate.issue("file_delete", "/tmp/a.txt")
        self.gate.verify(token, "file_delete", "/tmp/a.txt")
        with self.assertRaises(CapabilityReplayError):
            self.gate.verify(token, "file_delete", "/tmp/a.txt")

    def test_peek_does_not_consume_then_real_verify_burns(self):
        token = self.gate.issue("file_delete", "/tmp/a.txt")
        self.gate.verify(token, "file_delete", "/tmp/a.txt", consume=False)
        self.gate.verify(token, "file_delete", "/tmp/a.txt", consume=False)
        self.gate.require(token, "file_delete", "/tmp/a.txt")
        with self.assertRaises(CapabilityReplayError):
            self.gate.require(token, "file_delete", "/tmp/a.txt")


class TestGateFunction(unittest.TestCase):
    """Bina token action impossible: the callable must never run."""

    def setUp(self):
        self.gate = make_gate()
        self.calls = []

    def action(self, value):
        self.calls.append(value)
        return f"done:{value}"

    def test_bina_token_action_never_runs(self):
        for missing in (None, "", "garbage-token"):
            with self.subTest(token=repr(missing)):
                with self.assertRaises(CapabilityError):
                    self.gate.run_guarded(missing, "file_delete",
                                          "/tmp/a.txt", self.action, "x")
        self.assertEqual(self.calls, [])

    def test_expired_and_wrong_scope_action_never_runs(self):
        expired = self.gate.issue("file_delete", "/tmp/a.txt",
                                  ttl_seconds=10)
        with self.assertRaises(CapabilityExpiredError):
            self.gate.run_guarded(expired, "file_delete", "/tmp/a.txt",
                                  self.action, "x", now=NOW + 11)
        scoped = self.gate.issue("file_read", "/tmp/a.txt")
        with self.assertRaises(CapabilityScopeError):
            self.gate.run_guarded(scoped, "file_delete", "/tmp/a.txt",
                                  self.action, "x")
        self.assertEqual(self.calls, [])

    def test_valid_token_runs_action_once_replay_blocked(self):
        token = self.gate.issue("file_delete", "/tmp/a.txt")
        result = self.gate.run_guarded(token, "file_delete", "/tmp/a.txt",
                                       self.action, "x")
        self.assertEqual(result, "done:x")
        with self.assertRaises(CapabilityReplayError):
            self.gate.run_guarded(token, "file_delete", "/tmp/a.txt",
                                  self.action, "y")
        self.assertEqual(self.calls, ["x"])  # exactly one execution

    def test_action_failure_still_burns_token(self):
        def boom():
            self.calls.append("boom")
            raise RuntimeError("action failed")

        token = self.gate.issue("file_delete", "/tmp/a.txt")
        with self.assertRaises(RuntimeError):
            self.gate.run_guarded(token, "file_delete", "/tmp/a.txt", boom)
        with self.assertRaises(CapabilityReplayError):
            self.gate.run_guarded(token, "file_delete", "/tmp/a.txt", boom)
        self.assertEqual(self.calls, ["boom"])


class TestSecretHandling(unittest.TestCase):
    def test_missing_env_secret_fails_closed(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(CapabilityError):
                CapabilityGate()
            with self.assertRaises(CapabilityError):
                capability.issue_token("file_read", "/tmp/a.txt")

    def test_short_secret_rejected(self):
        with self.assertRaises(CapabilityError):
            CapabilityGate("too-short")
        with mock.patch.dict(os.environ,
                             {capability.SECRET_ENV_VAR: "too-short"}):
            with self.assertRaises(CapabilityError):
                CapabilityGate()

    def test_secret_never_in_repr_or_errors(self):
        gate = make_gate()
        self.assertNotIn(SECRET, repr(gate))
        token = gate.issue("file_delete", "/tmp/a.txt")
        gate.verify(token, "file_delete", "/tmp/a.txt")
        try:
            gate.verify(token, "file_delete", "/tmp/a.txt")
            self.fail("replay should have raised")
        except CapabilityReplayError as exc:
            self.assertNotIn(SECRET, str(exc))
            self.assertNotIn(token, str(exc))

    def test_env_secret_module_level_round_trip_and_replay(self):
        env = {capability.SECRET_ENV_VAR: "env-secret-" + "z" * 40}
        with mock.patch.dict(os.environ, env):
            token = capability.issue_token("mail_send", "friend@example.com")
            claims = capability.require_capability(
                token, "mail_send", "friend@example.com")
            self.assertEqual(claims["kind"], "mail_send")
            # Shared module gate: replay across module-level calls is caught.
            with self.assertRaises(CapabilityReplayError):
                capability.verify_token(token, "mail_send",
                                        "friend@example.com")

    def test_env_module_level_gate_blocks_action_without_token(self):
        env = {capability.SECRET_ENV_VAR: "env-secret-" + "q" * 40}
        calls = []
        with mock.patch.dict(os.environ, env):
            with self.assertRaises(CapabilityMissingError):
                capability.run_guarded(None, "pay", "invoice-1",
                                       lambda: calls.append(1))
            token = capability.issue_token("pay", "invoice-1")
            result = capability.run_guarded(
                token, "pay", "invoice-1",
                lambda: calls.append(1) or "paid")
            self.assertEqual(result, "paid")
        self.assertEqual(calls, [1])


if __name__ == "__main__":
    unittest.main()
