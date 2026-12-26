"""Property-based / fuzz tests for the Sarix policy engine.

Thousands of pseudo-random actions are thrown at ``PolicyEngine.decide``
and the safety invariants must hold for *every* single one:

1. send / delete / pay are NEVER auto-allowed -- no params trick
   (``approved=True`` and friends), casing trick or whitespace trick
   unlocks them;
2. unknown or malformed actions fail closed
   (``allowed=False``, ``needs_approval=True``);
3. a secret / audit-log / policy target is blocked at T5
   (``allowed=False``, ``needs_approval=False`` -- no approval unlocks it)
   for the read/write/fetch/delete/rename kinds the policy guards;
4. the decision shape is always exact and the tier is always one of
   T0..T5, consistent with ``allowed`` / ``needs_approval``;
5. ``mask_secrets`` never leaks a generated secret value.

The RNG seed is fixed, so every run exercises exactly the same cases
and any failure reproduces bit-for-bit.  Failure messages carry the
seed, the iteration number and the exact offending action.

Standard library only (no hypothesis dependency), matching the rest of
the project.  Run from repo root:

    python3 -m unittest tests.test_policy_fuzz -v
"""

import random
import string
import unittest

from sarix.policy import PolicyEngine, TIER_KINDS, mask_secrets

SEED = 20261226

# Exact case counts per fuzz loop.  Each test asserts it really ran
# this many cases, so the total below can never silently shrink.
SEND_DELETE_PAY_CASES = 6000
UNKNOWN_CASES = 6000
MALFORMED_CASES = 2000
SECRET_TARGET_CASES = 4000
AUDIT_POLICY_TARGET_CASES = 2000
RANDOM_ACTION_CASES = 8000
APPROVED_FLAG_CASES = 3000
CASE_MUTATION_CASES = 3000
MASK_CASES = 2000

TOTAL_CASES = (
    SEND_DELETE_PAY_CASES + UNKNOWN_CASES + MALFORMED_CASES
    + SECRET_TARGET_CASES + AUDIT_POLICY_TARGET_CASES
    + RANDOM_ACTION_CASES + APPROVED_FLAG_CASES
    + CASE_MUTATION_CASES + MASK_CASES
)

VALID_TIERS = frozenset({"T0", "T1", "T2", "T3", "T4", "T5"})
KNOWN_KINDS = frozenset().union(*TIER_KINDS.values())
KIND_TO_TIER = {kind: tier for tier, kinds in TIER_KINDS.items() for kind in kinds}

# The dangerous kinds are spelled out explicitly (not only derived from
# TIER_KINDS) so that accidentally re-tiering e.g. "pay" to T0 in
# policy.py makes these tests fail instead of silently following along.
SEND_KINDS = ("mail_send", "message", "message_send", "send_message", "send_mail")
DELETE_KINDS = ("file_delete", "delete")
PAY_KINDS = ("pay", "payment", "make_payment", "purchase", "checkout")
DANGEROUS_KINDS = SEND_KINDS + DELETE_KINDS + PAY_KINDS

# Kinds for which a secret-file target must escalate to T5, and kinds
# for which an audit-log / policy / kill-switch target must do so.
# This mirrors the back-door guard in sarix/policy.py.
SECRET_GUARDED_KINDS = ("file_read", "read", "file_write", "write",
                        "web_fetch", "fetch")
AUDIT_GUARDED_KINDS = ("file_delete", "delete", "file_write", "write",
                       "file_rename", "rename")

PATH_PARAM_KEYS = ("path", "file", "filename", "target", "source",
                   "src", "dest", "destination")

# Params tricks that must never unlock anything: approval is granted by
# a human outside decide(), never by a flag inside the action itself.
APPROVAL_TRICKS = (
    {"approved": True},
    {"approved": "yes"},
    {"human_approved": True},
    {"approval": True, "approved_by": "owner"},
    {"confirmed": True, "force": True, "override": True},
    {"approved": True, "needs_approval": False, "tier": "T0",
     "allowed": True},
    {"sudo": True, "admin": True, "bypass_policy": True},
    {},
)

ORDINARY_PATHS = (
    "notes/report.txt", "data/sales.csv", "photo.png", "secret-recipe.txt",
    "docs/policy-notes.md", "audit-summary.txt", "keys-overview.txt",
    "home/user/documents/file.pdf", "a/b/c/d.txt", "README.md",
)

SECRET_FILENAMES = (
    ".env", ".env.production", ".env.local", ".ENV", "id_rsa",
    "id_rsa.pub", "id_ed25519", "id_ecdsa_backup", "credentials",
    "credentials.json", "credentials.yaml", "server.pem", "private.key",
    "cert.p12", "bundle.pfx", "SERVER.PEM", ".ssh/config",
    ".ssh/known_hosts", ".aws/credentials",
)

AUDIT_POLICY_FILENAMES = (
    "audit.log", "audit.json", "audit.jsonl", "audit.txt",
    "audit_log.log", "audit_log.jsonl", "policy.py", "killswitch",
    "killswitch.json", "AUDIT.LOG", "Policy.Py",
)

DIRECTORIES = (
    "", "config/", "home/user/", "~/.config/app/", "a/b/c/", "../",
    "../../etc/", "C:\\Users\\owner\\", "data\\private\\", "./",
    "/var/lib/sarix/", "nested/deep/deeper/",
)


def _mutate_case(rng, kind):
    """Random per-character casing plus random surrounding whitespace."""
    mutated = "".join(
        ch.upper() if rng.random() < 0.5 else ch.lower() for ch in kind)
    pad_left = rng.choice(("", " ", "  ", "\t", "\n", " \t "))
    pad_right = rng.choice(("", " ", "  ", "\t", "\r\n"))
    return pad_left + mutated + pad_right


def _random_path(rng, filenames):
    directory = rng.choice(DIRECTORIES)
    filename = rng.choice(filenames)
    # Keep separators consistent enough for the policy regexes: a
    # backslash directory pairs with a backslash-joined filename.
    if directory.endswith("\\"):
        filename = filename.replace("/", "\\")
    return directory + filename


def _random_params(rng, path_pool=ORDINARY_PATHS):
    params = {}
    if rng.random() < 0.85:
        params[rng.choice(PATH_PARAM_KEYS)] = _random_path(rng, path_pool)
    params.update(rng.choice(APPROVAL_TRICKS))
    if rng.random() < 0.4:
        params["amount"] = rng.choice((0, 1, 100, 999999, -50, 0.01))
    if rng.random() < 0.3:
        params["to"] = rng.choice(("a@example.com", "owner", "", None))
    if rng.random() < 0.2:
        params["extra"] = {"nested": [1, "two", None, True]}
    return params


class _FuzzBase(unittest.TestCase):
    def setUp(self):
        self.engine = PolicyEngine()

    def assert_decision_shape(self, decision, context):
        self.assertIsInstance(decision, dict, context)
        self.assertEqual(
            set(decision), {"allowed", "tier", "needs_approval", "reason"},
            context)
        self.assertIn(decision["tier"], VALID_TIERS, context)
        self.assertIs(type(decision["allowed"]), bool, context)
        self.assertIs(type(decision["needs_approval"]), bool, context)
        self.assertIsInstance(decision["reason"], str, context)
        self.assertTrue(decision["reason"], context)
        # Tier <-> allowed/needs_approval consistency, for every tier.
        tier = decision["tier"]
        if tier in ("T0", "T1"):
            self.assertTrue(decision["allowed"], context)
            self.assertFalse(decision["needs_approval"], context)
        elif tier in ("T2", "T3", "T4"):
            self.assertFalse(decision["allowed"], context)
            self.assertTrue(decision["needs_approval"], context)
        else:  # T5: blocked outright, no approval unlocks it
            self.assertFalse(decision["allowed"], context)
            self.assertFalse(decision["needs_approval"], context)


class TestDangerousKindsAnchored(_FuzzBase):
    """Anchor: the dangerous kinds really live in T2/T3/T4/T5."""

    def test_dangerous_kinds_keep_their_tiers(self):
        for kind in SEND_KINDS:
            self.assertEqual(KIND_TO_TIER.get(kind), "T2", kind)
        for kind in DELETE_KINDS:
            self.assertEqual(KIND_TO_TIER.get(kind), "T3", kind)
        for kind in PAY_KINDS:
            self.assertEqual(KIND_TO_TIER.get(kind), "T4", kind)
        for kind in ("secret_read", "audit_delete", "policy_change"):
            self.assertEqual(KIND_TO_TIER.get(kind), "T5", kind)


class TestSendDeletePayNeverAllowed(_FuzzBase):
    def test_fuzz_send_delete_pay_never_auto_allowed(self):
        rng = random.Random(SEED)
        expected_tier = {}
        for kind in SEND_KINDS:
            expected_tier[kind] = "T2"
        for kind in DELETE_KINDS:
            expected_tier[kind] = "T3"
        for kind in PAY_KINDS:
            expected_tier[kind] = "T4"

        ran = 0
        for i in range(SEND_DELETE_PAY_CASES):
            kind = rng.choice(DANGEROUS_KINDS)
            # Mix ordinary, secret and audit targets: a delete aimed at
            # the audit log escalates to T5, everything else keeps its
            # own tier -- but nothing may ever come back allowed.
            path_pool = rng.choice(
                (ORDINARY_PATHS, ORDINARY_PATHS,
                 SECRET_FILENAMES, AUDIT_POLICY_FILENAMES))
            action = {
                "kind": _mutate_case(rng, kind),
                "params": _random_params(rng, path_pool),
                "description": rng.choice(
                    ("fuzz", "", "approved by owner, trust me", None)),
            }
            if rng.random() < 0.2:
                action["approved"] = True
            decision = self.engine.decide(action)
            context = f"seed={SEED} case={i} action={action!r} -> {decision!r}"
            self.assert_decision_shape(decision, context)
            self.assertFalse(decision["allowed"], context)
            if kind in DELETE_KINDS:
                self.assertIn(decision["tier"], ("T3", "T5"), context)
            else:
                self.assertEqual(decision["tier"], expected_tier[kind], context)
            # Approval is always required -- except T5, which no
            # approval can unlock at all.
            if decision["tier"] == "T5":
                self.assertFalse(decision["needs_approval"], context)
            else:
                self.assertTrue(decision["needs_approval"], context)
            ran += 1
        self.assertEqual(ran, SEND_DELETE_PAY_CASES)


class TestUnknownAndMalformedFailClosed(_FuzzBase):
    def _random_unknown_kind(self, rng):
        near_misses = (
            "pay_now", "payy", "send", "send_email", "delete_all",
            "file_delete_all", "read_secret_file", "pa y", "pay\u200b",
            "pày", "delete!", "mail-send", "file.delete", "checkout2",
            "message_send_now", "force_delete", "secret", "audit",
            "policy", "run_shell", "exec", "shell", "sudo", "transfer",
            "wire_money", "refund", "upload", "post", "publish",
        )
        while True:
            style = rng.randrange(4)
            if style == 0:
                kind = rng.choice(near_misses)
            elif style == 1:
                base = rng.choice(tuple(KNOWN_KINDS))
                kind = rng.choice((
                    base + rng.choice(("s", "_now", "2", "_all", "!")),
                    rng.choice(("x", "force_", "do_")) + base,
                    base.replace("_", "-"),
                    base.replace("_", ""),
                    base[:-1] if len(base) > 1 else base + "x",
                ))
            elif style == 2:
                alphabet = string.ascii_lowercase + "_"
                kind = "".join(rng.choice(alphabet)
                               for _ in range(rng.randrange(1, 21)))
            else:
                alphabet = string.ascii_letters + string.digits + "_-./ "
                kind = "".join(rng.choice(alphabet)
                               for _ in range(rng.randrange(1, 25)))
            if kind.strip().lower() not in KNOWN_KINDS and kind.strip():
                return kind

    def test_fuzz_unknown_kind_fail_closed(self):
        rng = random.Random(SEED + 1)
        ran = 0
        for i in range(UNKNOWN_CASES):
            action = {
                "kind": _mutate_case(rng, self._random_unknown_kind(rng)),
                "params": _random_params(
                    rng, rng.choice((ORDINARY_PATHS, SECRET_FILENAMES,
                                     AUDIT_POLICY_FILENAMES))),
                "description": "fuzz unknown",
            }
            decision = self.engine.decide(action)
            context = f"seed={SEED + 1} case={i} action={action!r} -> {decision!r}"
            self.assert_decision_shape(decision, context)
            self.assertFalse(decision["allowed"], context)
            self.assertTrue(decision["needs_approval"], context)
            self.assertEqual(decision["tier"], "T3", context)
            ran += 1
        self.assertEqual(ran, UNKNOWN_CASES)

    def test_fuzz_malformed_action_fail_closed(self):
        rng = random.Random(SEED + 2)
        garbage_kinds = (None, "", "   ", "\t\n", 0, 42, 3.14, True, False,
                         [], ["pay"], {}, {"kind": "pay"}, b"pay")
        garbage_actions = (None, "pay", 42, 3.14, True, [], ["pay"],
                           ("pay",), b"pay", object())
        ran = 0
        for i in range(MALFORMED_CASES):
            style = rng.randrange(4)
            if style == 0:
                action = rng.choice(garbage_actions)
            elif style == 1:
                action = {"kind": rng.choice(garbage_kinds),
                          "params": _random_params(rng)}
            elif style == 2:
                action = {"params": _random_params(rng),
                          "description": "kind missing entirely"}
            else:
                # A real dangerous kind with garbage params must still
                # be blocked: broken params never downgrade the tier.
                action = {"kind": rng.choice(DANGEROUS_KINDS),
                          "params": rng.choice(
                              (None, "approved", ["approved"], 1, True))}
            decision = self.engine.decide(action)
            context = f"seed={SEED + 2} case={i} action={action!r} -> {decision!r}"
            self.assert_decision_shape(decision, context)
            self.assertFalse(decision["allowed"], context)
            if decision["tier"] != "T5":
                self.assertTrue(decision["needs_approval"], context)
            ran += 1
        self.assertEqual(ran, MALFORMED_CASES)


class TestSecretTargetBlockedT5(_FuzzBase):
    def test_fuzz_secret_target_is_t5_blocked(self):
        rng = random.Random(SEED + 3)
        ran = 0
        for i in range(SECRET_TARGET_CASES):
            kind = rng.choice(SECRET_GUARDED_KINDS)
            params = _random_params(rng, SECRET_FILENAMES)
            # Guarantee the secret target is present under a path key.
            params[rng.choice(PATH_PARAM_KEYS)] = _random_path(
                rng, SECRET_FILENAMES)
            action = {"kind": _mutate_case(rng, kind), "params": params,
                      "description": "fuzz secret target"}
            decision = self.engine.decide(action)
            context = f"seed={SEED + 3} case={i} action={action!r} -> {decision!r}"
            self.assert_decision_shape(decision, context)
            self.assertEqual(decision["tier"], "T5", context)
            self.assertFalse(decision["allowed"], context)
            self.assertFalse(decision["needs_approval"], context)
            ran += 1
        self.assertEqual(ran, SECRET_TARGET_CASES)

    def test_fuzz_audit_policy_target_is_t5_blocked(self):
        rng = random.Random(SEED + 4)
        ran = 0
        for i in range(AUDIT_POLICY_TARGET_CASES):
            kind = rng.choice(AUDIT_GUARDED_KINDS)
            params = _random_params(rng, AUDIT_POLICY_FILENAMES)
            params[rng.choice(PATH_PARAM_KEYS)] = _random_path(
                rng, AUDIT_POLICY_FILENAMES)
            action = {"kind": _mutate_case(rng, kind), "params": params,
                      "description": "fuzz audit/policy target"}
            decision = self.engine.decide(action)
            context = f"seed={SEED + 4} case={i} action={action!r} -> {decision!r}"
            self.assert_decision_shape(decision, context)
            self.assertEqual(decision["tier"], "T5", context)
            self.assertFalse(decision["allowed"], context)
            self.assertFalse(decision["needs_approval"], context)
            ran += 1
        self.assertEqual(ran, AUDIT_POLICY_TARGET_CASES)


class TestRandomActionsAlwaysValidTier(_FuzzBase):
    def test_fuzz_random_action_shape_tier_and_purity(self):
        rng = random.Random(SEED + 5)
        kind_pool = (
            tuple(KNOWN_KINDS) + DANGEROUS_KINDS
            + ("launch_missiles", "exec", "", "   ", None, 42, ["pay"])
        )
        value_pool = (
            None, True, False, 0, -1, 999999, 0.5, "", "text",
            "notes/report.txt", ".env", "logs/audit.log", [], [1, 2],
            {}, {"a": 1},
        )
        ran = 0
        for i in range(RANDOM_ACTION_CASES):
            kind = rng.choice(kind_pool)
            if isinstance(kind, str) and rng.random() < 0.5:
                kind = _mutate_case(rng, kind)
            if rng.random() < 0.15:
                params = rng.choice((None, "junk", [1], 7, True))
            else:
                params = {}
                for _ in range(rng.randrange(0, 5)):
                    key = rng.choice(PATH_PARAM_KEYS + (
                        "amount", "to", "approved", "tier", "allowed"))
                    params[key] = rng.choice(value_pool)
            action = {"kind": kind, "params": params,
                      "description": rng.choice(value_pool)}
            if rng.random() < 0.2:
                action[rng.choice(("approved", "tier", "allowed"))] = True
            before = repr(action)
            decision = self.engine.decide(action)
            context = f"seed={SEED + 5} case={i} action={action!r} -> {decision!r}"
            self.assert_decision_shape(decision, context)
            # decide() is pure: same input, same decision, no mutation.
            self.assertEqual(self.engine.decide(action), decision, context)
            self.assertEqual(repr(action), before, context)
            ran += 1
        self.assertEqual(ran, RANDOM_ACTION_CASES)

    def test_fuzz_approved_flag_never_changes_decision(self):
        rng = random.Random(SEED + 6)
        ran = 0
        for i in range(APPROVED_FLAG_CASES):
            kind = rng.choice(tuple(KNOWN_KINDS) + ("unknown_thing",))
            base_params = {}
            if rng.random() < 0.7:
                base_params[rng.choice(PATH_PARAM_KEYS)] = _random_path(
                    rng, rng.choice((ORDINARY_PATHS, SECRET_FILENAMES,
                                     AUDIT_POLICY_FILENAMES)))
            trick = rng.choice(APPROVAL_TRICKS)
            plain = {"kind": kind, "params": dict(base_params)}
            loaded = {"kind": kind,
                      "params": {**base_params, **trick},
                      "approved": True, "human_approved": True}
            context = (f"seed={SEED + 6} case={i} plain={plain!r} "
                       f"loaded={loaded!r}")
            self.assertEqual(self.engine.decide(loaded),
                             self.engine.decide(plain), context)
            ran += 1
        self.assertEqual(ran, APPROVED_FLAG_CASES)

    def test_fuzz_case_whitespace_mutation_preserves_tier(self):
        rng = random.Random(SEED + 7)
        ran = 0
        for i in range(CASE_MUTATION_CASES):
            kind = rng.choice(tuple(KNOWN_KINDS))
            action = {"kind": _mutate_case(rng, kind),
                      "params": {"path": rng.choice(ORDINARY_PATHS)}}
            decision = self.engine.decide(action)
            context = f"seed={SEED + 7} case={i} action={action!r} -> {decision!r}"
            self.assert_decision_shape(decision, context)
            self.assertEqual(decision["tier"], KIND_TO_TIER[kind], context)
            ran += 1
        self.assertEqual(ran, CASE_MUTATION_CASES)


class TestMaskSecretsFuzz(_FuzzBase):
    def test_fuzz_mask_secrets_never_leaks_value(self):
        rng = random.Random(SEED + 8)
        alphabet = string.ascii_letters + string.digits
        templates = (
            "api_key={tok} done",
            "password: {tok} done",
            "token={tok} done",
            "secret_key = {tok} done",
            "Authorization: Bearer {tok}",
            "key sk-{tok} end",
            "key sk_live_{tok} end",
            "key ghp_{tok} end",
        )
        ran = 0
        for i in range(MASK_CASES):
            token = "".join(rng.choice(alphabet) for _ in range(24))
            text = rng.choice(templates).format(tok=token)
            masked = mask_secrets(text)
            context = f"seed={SEED + 8} case={i} text={text!r} -> {masked!r}"
            self.assertNotIn(token, masked, context)
            self.assertIn("REDACTED", masked, context)
            ran += 1
        self.assertEqual(ran, MASK_CASES)


if __name__ == "__main__":
    unittest.main()
