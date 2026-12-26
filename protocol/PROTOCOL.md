# Sarix Signed Action Protocol — v1

**Ek hi protocol, sab bhashaon ke liye.** Whether an action is proposed by the
Python core, a TypeScript client, a Rust desktop shell, a Go service, or a
phone companion, it travels in the same signed envelope, is judged by the same
policy tiers, may carry the same capability token, and lands in the same
hash-chained audit log. This document is the contract; `vectors.json` beside
it is the executable proof. An implementation that reproduces every vector
byte-for-byte is conformant; one that does not, is not — no matter what its
own tests say.

Status: **v1, implemented and verified in Python** (`sarix/policy.py`,
`sarix/audit.py`, pinned by `tests/test_protocol_vectors.py`).
TypeScript / Rust / Go implementations do not exist yet — §9 tells their
authors exactly how to use the vectors. Nothing in this document claims
otherwise.

The safety layer described here is never paywalled and never optional
(see `docs/SAFETY.md`). The model proposes; the Shield disposes.

---

## 1. Canonical JSON (the foundation everything signs)

Every hash and signature in this protocol is computed over **canonical JSON**
encoded as UTF-8 bytes:

| Rule | Requirement |
|---|---|
| Key order | Object keys sorted ascending (lexicographic). Keys **MUST** be ASCII `[a-z0-9_]` in signed payloads, so every language sorts them identically. |
| Separators | `,` and `:` with **no whitespace** anywhere. |
| Strings | Raw UTF-8 for non-ASCII (Hindi text stays Hindi — never `\uXXXX` escapes). Escape only `"`, `\`, and control characters (`\b \f \n \r \t`, others as `\u00xx` lowercase hex). **No HTML escaping** (`<`, `>`, `&` stay literal). U+2028/U+2029 **MUST NOT** appear in signed payloads. |
| Numbers | **Integers only** in signed payloads. No floats, ever — float formatting differs across languages and would silently break signatures. Money is integer minor units (`amount_minor`), time is integer epoch seconds. |
| Literals | `true`, `false`, `null` lowercase. |
| Duplicates | Duplicate object keys are invalid input; reject, don't guess. |

Python reference (exactly what `sarix/audit.py` uses):

```python
json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
```

`vectors.json → canonical_json` pins this down with key-ordering, nesting,
unicode, escaping, and empty-container cases, each with its SHA-256.

## 2. Action envelope

One proposed action = one envelope. JSON object:

```json
{
  "v": 1,
  "id": "act_01",
  "ts": "2026-12-26T04:40:52Z",
  "actor":  { "id": "agent:planner", "kind": "agent" },
  "action": { "kind": "file_rename",
              "params": { "source": "old.txt", "dest": "new.txt" },
              "description": "Rename old.txt to new.txt" },
  "capability": null,
  "nonce": "n-0001",
  "idempotency_key": "idem-0001",
  "sig": { "alg": "HMAC-SHA256", "kid": "test-key-1", "value": "<hex>" }
}
```

| Field | Rules |
|---|---|
| `v` | Protocol version, integer. This document is `1`. Unknown versions **MUST** be rejected, not best-efforted. |
| `id` | Unique action id (string). Referenced by audit events and approvals. |
| `ts` | RFC 3339 UTC, second precision, `Z` suffix. Informational; freshness decisions use the capability token's `iat`/`exp` and the receiver's clock, never `ts` alone. |
| `actor.id` / `actor.kind` | Who proposes: `human`, `agent`, `skill`, or `device`, with a stable id (`human:owner`, `agent:planner`). |
| `action.kind` | The policy kind (§4). Lowercase `snake_case`; receivers lowercase before lookup. Unknown kinds fail closed (§4). |
| `action.params` | Object, integer/string/bool/null/array/object values only (§1). An `approved` flag inside `params` means **nothing** — approval never travels inside the action it approves. |
| `action.description` | Human-readable, shown verbatim in approval prompts. |
| `capability` | A capability token string (§3) or `null`. |
| `nonce` | Unique per envelope from this actor; receivers **SHOULD** keep a replay cache for the token lifetime. |
| `idempotency_key` | Same key + same envelope = same outcome; safe to retry a submission, never safe to double-execute a T2+ action. |
| `sig.alg` | `HMAC-SHA256` in v1. The field exists so v2 can add `Ed25519` without breaking the envelope shape (see §8). |
| `sig.kid` | Key id; the receiver maps it to a key out of band. Unknown `kid` = reject. |
| `sig.value` | Lowercase hex HMAC-SHA256 (64 chars). |

**Signing input** (domain-separated, so an envelope signature can never be
replayed as a capability signature or vice versa):

```
"sarix-action-v1\n" + canonical_json(envelope_without_sig)
```

Verify with a constant-time comparison (`hmac.compare_digest`,
`crypto.timingSafeEqual`, `subtle`, `hmac.Equal` — §9). A bad signature, a
missing field, or a non-integer number anywhere in the signed body means the
envelope is rejected **before** policy is even consulted, and the rejection
itself is audited (§5).

## 3. Capability token

A capability token is a narrow, expiring grant: *"this actor may propose these
kinds, up to this tier, under these paths, until this time."* It **narrows**
what policy allows; it can never widen it (§4 composition rule).

Compact form — three dot-separated parts, base64url **without padding**:

```
sarix-cap-v1.<base64url(canonical_json(payload))>.<base64url(signature)>
```

Payload:

```json
{
  "v": 1, "kid": "test-key-1", "sub": "agent:planner", "aud": "sarix",
  "iat": 1766724000, "exp": 1766727600, "jti": "cap-0001",
  "scope": { "kinds": ["file_read", "file_rename"],
             "max_tier": "T1", "paths": ["sandbox/**"] },
  "single_use": false
}
```

**Signing input** is the ASCII string `sarix-cap-v1.<payload-part>` (the
encoded part, exactly as transmitted — never re-encode and sign that).

Verification, in order; first failure wins, with these error codes:

1. Shape: exactly 3 parts, prefix `sarix-cap-v1` → else `malformed`.
2. Signature: constant-time HMAC check under `kid`'s key → else `bad_signature`.
   (Check the signature *before* trusting any payload field, including `exp`.)
3. `v == 1`, `aud == "sarix"`, `sub` matches the envelope's `actor.id`
   → else `malformed` / `wrong_audience` / `wrong_subject`.
4. `scope.max_tier` ∈ {`T0`,`T1`,`T2`,`T3`} → `T4`/`T5` is
   `max_tier_forbidden`. **No token can ever authorize payment or
   secret/policy/audit access** — those are not delegable, by design.
5. Time: `iat <= now + 60` (60 s clock-skew allowance) else `not_yet_valid`;
   `now < exp` else `expired`. (`exp` is exclusive: at `now == exp` the token
   is dead — pinned by a vector.)
6. `jti` not on the receiver's revocation denylist → else `revoked`.
   `single_use: true` tokens are burned on first accepted use.

Scope matching for a concrete action: `action.kind` ∈ `scope.kinds`
(or `scope.kinds == ["*"]`), the action's policy tier ≤ `max_tier`, and every
path-like param (`path`, `source`, `dest`, …) matches a `scope.paths` glob
(empty `paths` = no path-bearing action is in scope). Out of scope is not an
error in the token — it simply grants nothing, and policy decides alone.

## 4. Policy tiers and the composition rule

Deterministic, model-independent. The reference implementation is
`sarix/policy.py`; `vectors.json → policy_decisions` pins 22 cases.

| Tier | Meaning | Kinds (examples) | Decision |
|---|---|---|---|
| **T0** | read / find / list / fetch | `file_read`, `file_find`, `web_extract`, `stop`, `noop` | `allowed=true`, no approval |
| **T1** | reversible write / draft | `file_write`, `file_rename`, `mail_draft` | `allowed=true`, no approval |
| **T2** | send externally | `mail_send`, `message_send` | approval required |
| **T3** | delete | `file_delete` | approval required |
| **T4** | move money | `pay`, `payment`, `checkout` | **never auto-allowed**; explicit human approval outside the policy engine, every time |
| **T5** | secrets / audit / policy | `secret_read`, `audit_delete`, `policy_change` | **blocked outright**; no approval unlocks it |

Fail-closed rules, all vector-pinned:

- **Unknown or missing kind** → treated as T3, `allowed=false`,
  `needs_approval=true`. Silence is never consent.
- **Back doors are T5 whatever the kind claims**: `file_read` on `.env`,
  `*.pem`, `~/.ssh/…`, `credentials…` is secret access; `file_delete` /
  `file_write` / `file_rename` on the audit log, `policy.py`, or the kill
  switch is audit/policy tampering. (Narrow patterns: `secret-recipe.txt`
  is an ordinary file and stays T0 — also pinned.)
- **Approval flags in `params` are ignored**, including for T4. Approval is
  a human act recorded outside the envelope, never a field inside it.

**Composition** — an action executes automatically only if **all** hold:

```
policy.allowed  AND  (no capability required by deployment
                      OR capability valid AND action in scope)
```

A valid in-scope capability never turns a T2/T3 approval into an auto-allow,
never touches T4's human-only rule, and never unblocks T5. It answers *"is
this actor allowed to ask?"*; policy answers *"may this run unattended?"*.
Both questions, every time.

A decision is `{allowed, tier, needs_approval, reason}`. The first three are
protocol; `reason` is human text and may differ per implementation/language.

## 5. Audit chain

Append-only JSON Lines, one entry per line, SHA-256 hash-chained. Reference:
`sarix/audit.py`.

```json
{"seq":1,"ts":"2026-12-26T04:40:52+00:00","event":{...},"prev_hash":"000…0","hash":"<hex>"}
```

- `seq` starts at 1 and increments by 1; gaps or reordering break the chain.
- `prev_hash` is the previous entry's `hash`; the first entry uses the
  **genesis hash**: 64 zero characters.
- `hash = sha256_hex(canonical_json({seq, ts, event, prev_hash}))` — note
  `hash` itself is excluded, everything else is in.
- `event` is an object; secret-shaped strings inside it are masked
  (`***REDACTED***`) **before** hashing and writing, so a credential can
  never land in the log in clear text.
- Verification recomputes every link and reports the first broken `seq`
  (`broken_at`), or `ok` with the entry count. A missing/empty log is a valid
  empty chain.
- Appending to a chain that does not verify **MUST** refuse (fail closed)
  rather than extend tampered history. File mode `0600`, fsync before ack.

What this proves and what it doesn't: editing, deleting, or reordering any
earlier line is **detectable** and pinpointed. It does not stop someone who
can rewrite the *whole* file and recompute the chain — that needs an external
anchor (the signed-anchor work in `sarix/crypto_box.py` / `docs/CRYPTO.md`),
and this protocol does not pretend otherwise.

Every envelope outcome is audited: `action_decided` (with tier + decision),
`action_executed`, approval granted/denied, signature/capability rejections,
kill-switch stops. If it happened and it isn't in the chain, it didn't happen
through Sarix.

## 6. Conformance vectors (`vectors.json`)

| Section | Pins |
|---|---|
| `test_key` | Public test-only HMAC key (`kid: test-key-1`). **Never** sign real actions with it. |
| `canonical_json` | 6 inputs → canonical string + SHA-256 (ordering, nesting, Hindi unicode, escapes, empties). |
| `policy_decisions` | 22 actions → `{allowed, tier, needs_approval}` (every tier, back doors, fail-closed, approved-flag-ignored). |
| `audit_chain` | 3-entry chain with per-entry `canonical_payload`, plus a tamper case (`broken_at: 2`). |
| `action_envelopes` | 2 signed envelopes (T1 rename; T2 mail with Hindi subject) with exact `signing_input`. |
| `capability_tokens` | 5 tokens: valid, expired-at-`exp`, not-yet-valid, `max_tier` T4 forbidden, tampered payload — each with `verify_at` so time checks are deterministic. |

Python conformance: `python3 -m unittest tests.test_protocol_vectors -v`
(from the repo root). It verifies the vectors against the live
`sarix.policy.PolicyEngine` and `sarix.audit.AuditLog` — so if the Python
implementation ever drifts from this protocol, the test goes red.

## 7. Versioning

- `v` is an integer in the envelope, the capability payload, and the domain
  strings (`sarix-action-v1`, `sarix-cap-v1`). A breaking change bumps all
  three together; old signatures stay verifiable under their own version.
- Additive optional fields inside `params`/`event` are not breaking. New
  action kinds are not breaking (unknown kinds already fail closed).
- Receivers reject unknown `v` and unknown `sig.alg`. No silent downgrade.

## 8. Security notes (honest limits)

- **HMAC is symmetric**: whoever can verify can also forge. In v1 that is
  acceptable because Sarix is local-first and single-owner — signer and
  verifier are the same trust domain (your machine, your companion). It is
  **not** sufficient for multi-party delegation; that is what the reserved
  `Ed25519` `alg` value is for, and v1 does not claim it.
- Keys live outside the protocol: env or `0600` files, never in envelopes,
  audit events, or logs. `kid` rotation = issue under the new `kid`, keep the
  old key verify-only until its tokens expire.
- Timestamps and nonces limit replay; they do not replace transport security.
  On a LAN, treat the companion token rules in `sarix/companion.py` as part
  of the deployment contract.
- The policy tier table is the security boundary. Adding a kind to T0/T1 is a
  security decision, reviewed like one — not a convenience.

## 9. Using the vectors from TypeScript / Rust / Go

General recipe, same for every language: load `vectors.json`, and for each
section assert your implementation reproduces it exactly — canonical strings
byte-for-byte, hashes/signatures hex-for-hex, decisions field-for-field,
token verdicts at the given `verify_at`. Run it in CI; a vector failure is a
protocol break, not a test to update. (Updating vectors requires bumping
this document and re-deriving them from the Python reference.)

**TypeScript / JavaScript**
- Canonicalize by recursively rebuilding objects with sorted keys, then
  `JSON.stringify` — it emits raw UTF-8, minimal escapes, no spaces, matching
  §1 for the allowed value types. Reject non-integer numbers before signing
  (`Number.isInteger`); JS numbers are doubles, so integers above 2^53 are
  out of protocol.
- HMAC: `crypto.createHmac("sha256", key)`; compare with
  `crypto.timingSafeEqual` (check lengths first — it throws on mismatch).
- base64url: `Buffer.toString("base64url")` (already unpadded).

**Rust**
- `serde_json` with the default `preserve_order` feature **off** stores maps
  in a `BTreeMap` — keys come out sorted, separators compact, non-ASCII raw.
  That is §1. If `preserve_order` is on anywhere in your dependency tree,
  canonicalize explicitly instead of trusting map order.
- HMAC/SHA-256: `hmac` + `sha2` crates; constant-time compare via `subtle`
  (`ConstantTimeEq`). base64url-no-pad: `base64` crate `URL_SAFE_NO_PAD`.
- Integers: deserialize signed payloads into `i64`-typed structures; a float
  in a signed field is a rejection, not a coercion.

**Go**
- `encoding/json` sorts map keys and compacts separators, **but** HTML-escapes
  `<`, `>`, `&` by default — that breaks §1. Use an `Encoder` with
  `SetEscapeHTML(false)` (and trim its trailing newline), or a dedicated
  canonical encoder. Struct field order is declaration order, *not* sorted —
  canonicalize through `map[string]any` or explicit key sorting, never by
  marshaling a struct and hoping.
- Decode numbers with `UseNumber()` and reject anything that is not an
  integer literal; `float64` round-trips will corrupt large integers.
- HMAC: `crypto/hmac` + `crypto/sha256`; compare with `hmac.Equal`.
  base64url: `encoding/base64.RawURLEncoding`.

All three: the Hindi strings in the vectors are deliberate. If your stack
escapes, normalizes (NFC/NFD), or mojibakes them, your canonical bytes differ
and every signature fails — the vectors catch that on day one, which is the
point.
