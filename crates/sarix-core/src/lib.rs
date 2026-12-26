//! `sarix-core` — OpenSarix core safety primitives in Rust.
//!
//! Two pieces, both ports of the reference Python implementation
//! (`sarix/policy.py`, `sarix/audit.py`), standard library only,
//! zero external dependencies:
//!
//! - [`policy`] — T0–T5 action classification. Read/reversible-write
//!   (T0/T1) auto-allow; send (T2), delete (T3) and pay (T4) are
//!   **never allowed without explicit human approval**; secrets /
//!   audit / policy actions (T5) are blocked outright. Unknown actions
//!   fail closed.
//! - [`audit`] — append-only SHA-256 hash-chained audit log with
//!   secret masking, tamper detection and an HMAC-SHA256 head anchor.
//! - [`sha256`] — SHA-256 / HMAC-SHA256 implemented in-crate from
//!   FIPS 180-4 / RFC 2104, pinned by NIST/RFC test vectors.
//!
//! The policy layer is the one part of Sarix that is never paywalled
//! and never optional.
//!
//! # Example
//!
//! ```
//! use sarix_core::policy::{decide, Action, Tier};
//! use sarix_core::audit::AuditChain;
//!
//! let decision = decide(&Action::new("mail_send"));
//! assert!(!decision.allowed);          // send needs a human
//! assert!(decision.needs_approval);
//! assert_eq!(decision.tier, Tier::T2);
//!
//! let mut log = AuditChain::new();
//! log.append("2026-12-26T00:00:00Z", "mail_send blocked T2").unwrap();
//! assert!(log.verify().ok);
//! ```

#![forbid(unsafe_code)]

pub mod audit;
pub mod policy;
pub mod sha256;

pub use audit::{AuditChain, AuditError, Entry, VerifyReport, GENESIS_HASH};
pub use policy::{decide, mask_secrets, Action, Decision, PolicyEngine, Tier};
