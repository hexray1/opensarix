# sarix-core (Rust)

OpenSarix core safety primitives in Rust: the **T0–T5 policy decision
engine** and the **SHA-256 hash-chained audit log**, ported from the
reference Python implementation (`../../sarix/policy.py`,
`../../sarix/audit.py`). Standard library only — **zero external
dependencies**. SHA-256 and HMAC-SHA256 are implemented in-crate
(`src/sha256.rs`) from FIPS 180-4 / RFC 2104 and pinned by NIST/RFC
test vectors.

> **⚠️ Compile status: UNTESTED.** This crate was written on a machine
> with no Cargo/rustc available, so it has **not yet been compiled or
> test-run**. The code is written to be correct, idiomatic Rust
> (edition 2021, `#![forbid(unsafe_code)]`) with unit + integration +
> doc tests included, but until someone runs the commands below on a
> machine with a Rust toolchain, treat build success as unverified.
> First person to run it: please update this section with the result.

## Verify (needs Rust ≥ 1.70)

```sh
cd crates/sarix-core
cargo test
cargo clippy -- -D warnings   # optional
```

## Policy tiers

| Tier | Meaning | Decision |
|------|---------|----------|
| T0 | read / find / list / fetch | auto-allowed |
| T1 | reversible write / rename / draft | auto-allowed |
| T2 | send mail / message | **human approval required** |
| T3 | delete a file | **human approval required** |
| T4 | pay / payment | **never auto-allowed** |
| T5 | read secrets / delete audit / change policy | blocked outright, no unlock |

Hard rules, identical to the Python engine:

- **Send / delete / pay are never allowed without approval** — an
  `approved=true` flag inside action params is ignored; approval is
  given by a human, outside `decide()`.
- Unknown or malformed actions fail closed (T3, approval required).
- Back doors are T5: reading `.env` / `id_rsa` / `*.pem` /
  `.aws/credentials` / `.ssh/*` via `file_read`, or deleting/writing
  `audit.log` / `policy.py` / `killswitch`, is blocked outright.
- `mask_secrets()` hides API keys, passwords, bearer tokens, PEM
  blocks and well-known token shapes in log text (regex-free scanner;
  mirrors the Python patterns, not byte-identical).

## Audit hash chain

```rust
use sarix_core::audit::AuditChain;

let mut log = AuditChain::new();
log.append("2026-12-26T00:00:00Z", "core started")?;
log.append("2026-12-26T00:01:00Z", "mail_send blocked T2")?;
assert!(log.verify().ok);

// Anchor the head hash outside the log so a full rewrite is caught:
let anchor = log.anchor_hmac(b"key-the-log-writer-does-not-hold");
assert!(log.verify_anchor(b"key-the-log-writer-does-not-hold", &anchor));
# Ok::<(), sarix_core::AuditError>(())
```

- Entry hash = SHA-256 over canonical JSON `{seq, ts, event,
  prev_hash}` (sorted keys, compact separators — same canonical form
  as the Python log; here `event` is a string, in Python a nested
  object, so hashes are not cross-compatible between the two).
- Events are secret-masked before hashing/storage.
- Appending to a chain that does not verify is refused (fail closed).
- JSONL persistence: `to_jsonl` / `from_jsonl`, `append_to_file`
  (Unix mode `0o600`, fsync) / `load_file`.
- Tamper-*detectable*, not tamper-proof: someone who can rewrite the
  whole file can recompute the chain — that is what the HMAC anchor
  (recorded elsewhere) is for.

## Limits (seema)

- **Not compiled/tested yet** — see the warning above. No CI job runs
  this crate yet.
- Timestamps are caller-supplied strings; the core owns the clock
  (keeps the crate deterministic and `std`-only).
- The SHA-256/HMAC code is a clean spec implementation, not
  side-channel-hardened; fine for audit chaining/anchoring, not a
  general crypto library. Anchor comparison is constant-time.
- `mask_secrets` is a hand-written scanner, not the Python regex set;
  exotic secret shapes may differ. It errs on the side of redacting
  labelled values and known token prefixes.
- File append holds no inter-process lock (Python uses `flock`);
  single-writer assumption until a locking story lands.
- No FFI/Python bindings yet — this is the native core other Sarix
  surfaces can embed later.

## Layout

```
crates/sarix-core/
├── Cargo.toml            # zero dependencies
├── README.md             # this file
├── src/
│   ├── lib.rs            # crate docs + re-exports
│   ├── policy.rs         # T0–T5 decide() + mask_secrets()
│   ├── audit.rs          # hash-chained AuditChain + HMAC anchor
│   └── sha256.rs         # SHA-256 + HMAC-SHA256 (std-only)
└── tests/
    └── integration.rs    # policy -> audit -> anchor end-to-end
```

License: Apache-2.0 (same as OpenSarix). The policy/audit layer is
never paywalled.
