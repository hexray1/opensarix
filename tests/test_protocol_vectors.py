"""Conformance tests: protocol/vectors.json vs the Python implementation.

The vectors are the cross-language contract (protocol/PROTOCOL.md). This
test pins them to the live Python code so implementation drift turns red:

- canonical JSON + SHA-256        (reference rules, PROTOCOL.md section 1)
- policy decisions                (sarix.policy.PolicyEngine, section 4)
- audit hash chain + tamper case  (sarix.audit.AuditLog, section 5)
- signed action envelopes         (HMAC reference verify, section 2)
- capability tokens               (HMAC reference verify, section 3)

TypeScript/Rust/Go implementations must reproduce the same vectors; see
PROTOCOL.md section 9. Run from repo root:

    python3 -m unittest tests.test_protocol_vectors -v
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import tempfile
import unittest
from pathlib import Path

from sarix.audit import GENESIS_HASH, AuditLog, _entry_hash
from sarix.policy import PolicyEngine

VECTORS_PATH = Path(__file__).resolve().parent.parent / "protocol" / "vectors.json"
VECTORS = json.loads(VECTORS_PATH.read_text(encoding="utf-8"))
TEST_KEY = bytes.fromhex(VECTORS["test_key"]["key_hex"])


def canonical(obj) -> str:
    """PROTOCOL.md section 1; identical to sarix.audit._canonical."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def b64url_decode(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


class TestCanonicalJsonVectors(unittest.TestCase):
    def test_canonical_strings_and_hashes(self):
        self.assertGreaterEqual(len(VECTORS["canonical_json"]), 6)
        for case in VECTORS["canonical_json"]:
            with self.subTest(case=case["name"]):
                self.assertEqual(canonical(case["input"]), case["canonical"])
                digest = hashlib.sha256(case["canonical"].encode("utf-8"))
                self.assertEqual(digest.hexdigest(), case["sha256"])


class TestPolicyDecisionVectors(unittest.TestCase):
    def test_decisions_match_policy_engine(self):
        engine = PolicyEngine()
        tiers_seen = set()
        for case in VECTORS["policy_decisions"]:
            with self.subTest(case=case["name"]):
                decision = engine.decide(case["action"])
                for field in ("allowed", "tier", "needs_approval"):
                    self.assertEqual(decision[field], case["expected"][field],
                                     f"{case['name']}: {field}")
                tiers_seen.add(case["expected"]["tier"])
        # The vector set must cover the whole tier table.
        self.assertEqual(tiers_seen, {"T0", "T1", "T2", "T3", "T4", "T5"})


class TestAuditChainVectors(unittest.TestCase):
    def test_chain_hashes_match_audit_implementation(self):
        chain = VECTORS["audit_chain"]
        self.assertEqual(chain["genesis_hash"], GENESIS_HASH)
        prev = GENESIS_HASH
        for entry in chain["entries"]:
            with self.subTest(seq=entry["seq"]):
                self.assertEqual(entry["prev_hash"], prev)
                payload = {"seq": entry["seq"], "ts": entry["ts"],
                           "event": entry["event"],
                           "prev_hash": entry["prev_hash"]}
                self.assertEqual(canonical(payload),
                                 entry["canonical_payload"])
                # Pin the vector to the live implementation's hash function.
                self.assertEqual(
                    _entry_hash(entry["seq"], entry["ts"], entry["event"],
                                entry["prev_hash"]),
                    entry["hash"])
                prev = entry["hash"]

    def test_chain_verifies_and_tamper_is_pinpointed(self):
        chain = VECTORS["audit_chain"]
        lines = [canonical({k: e[k] for k in
                            ("seq", "ts", "event", "prev_hash", "hash")})
                 for e in chain["entries"]]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.log"
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.assertEqual(AuditLog(path).verify(),
                             {"ok": True, "count": len(lines),
                              "broken_at": None})

            tamper = chain["tamper_case"]
            entries = [json.loads(line) for line in lines]
            target = entries[tamper["mutate"]["seq"] - 1]
            target["event"]["detail"] = tamper["mutate"]["event_detail"]
            path.write_text(
                "\n".join(canonical(e) for e in entries) + "\n",
                encoding="utf-8")
            result = AuditLog(path).verify()
            self.assertEqual(result["ok"], tamper["expected"]["ok"])
            self.assertEqual(result["broken_at"],
                             tamper["expected"]["broken_at"])


class TestActionEnvelopeVectors(unittest.TestCase):
    def test_envelope_signatures(self):
        for case in VECTORS["action_envelopes"]:
            with self.subTest(case=case["name"]):
                envelope = case["envelope"]
                self.assertEqual(envelope["v"], VECTORS["version"])
                self.assertEqual(envelope["sig"]["alg"], "HMAC-SHA256")
                self.assertEqual(envelope["sig"]["kid"],
                                 VECTORS["test_key"]["kid"])
                body = {k: v for k, v in envelope.items() if k != "sig"}
                signing_input = "sarix-action-v1\n" + canonical(body)
                self.assertEqual(signing_input, case["signing_input"])
                expected = hmac.new(TEST_KEY, signing_input.encode("utf-8"),
                                    hashlib.sha256).hexdigest()
                self.assertTrue(hmac.compare_digest(
                    expected, envelope["sig"]["value"]))

    def test_tampered_envelope_fails_verification(self):
        case = VECTORS["action_envelopes"][0]
        body = {k: v for k, v in case["envelope"].items() if k != "sig"}
        body["action"] = {**body["action"], "kind": "file_delete"}
        signing_input = "sarix-action-v1\n" + canonical(body)
        forged = hmac.new(TEST_KEY, signing_input.encode("utf-8"),
                          hashlib.sha256).hexdigest()
        self.assertFalse(hmac.compare_digest(
            forged, case["envelope"]["sig"]["value"]))


def verify_capability(token: str, verify_at: int) -> dict:
    """Reference verifier, PROTOCOL.md section 3 (first failure wins)."""
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "sarix-cap-v1":
        return {"valid": False, "error": "malformed"}
    signing_input = f"sarix-cap-v1.{parts[1]}"
    expected = hmac.new(TEST_KEY, signing_input.encode("ascii"),
                        hashlib.sha256).digest()
    try:
        presented = b64url_decode(parts[2])
    except (ValueError, base64.binascii.Error):
        return {"valid": False, "error": "bad_signature"}
    if not hmac.compare_digest(expected, presented):
        return {"valid": False, "error": "bad_signature"}
    try:
        payload = json.loads(b64url_decode(parts[1]).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {"valid": False, "error": "malformed"}
    if payload.get("v") != 1 or payload.get("aud") != "sarix":
        return {"valid": False, "error": "malformed"}
    if payload.get("scope", {}).get("max_tier") not in ("T0", "T1", "T2", "T3"):
        return {"valid": False, "error": "max_tier_forbidden"}
    if payload["iat"] > verify_at + 60:
        return {"valid": False, "error": "not_yet_valid"}
    if verify_at >= payload["exp"]:
        return {"valid": False, "error": "expired"}
    return {"valid": True, "error": None}


class TestCapabilityTokenVectors(unittest.TestCase):
    def test_token_verdicts(self):
        for case in VECTORS["capability_tokens"]:
            with self.subTest(case=case["name"]):
                if case["payload"] is not None:
                    payload_part = case["token"].split(".")[1]
                    decoded = json.loads(
                        b64url_decode(payload_part).decode("utf-8"))
                    self.assertEqual(decoded, case["payload"])
                    # Payload part must be canonical JSON, base64url-unpadded.
                    self.assertNotIn("=", payload_part)
                    self.assertEqual(
                        b64url_decode(payload_part).decode("utf-8"),
                        canonical(case["payload"]))
                self.assertEqual(
                    verify_capability(case["token"], case["verify_at"]),
                    case["expected"])


class TestVectorFileShape(unittest.TestCase):
    def test_header_and_sections_present(self):
        self.assertEqual(VECTORS["protocol"], "sarix-action")
        self.assertEqual(VECTORS["version"], 1)
        self.assertIn("test-only", VECTORS["test_key"]["warning"].lower())
        for section in ("canonical_json", "policy_decisions", "audit_chain",
                        "action_envelopes", "capability_tokens"):
            self.assertIn(section, VECTORS)


if __name__ == "__main__":
    unittest.main()
