//! End-to-end: policy decision -> audit entry -> verify -> anchor,
//! the way the Sarix core is expected to compose the crate.

use sarix_core::audit::AuditChain;
use sarix_core::policy::{decide, Action, Tier};
use sarix_core::sha256::sha256_hex;

#[test]
fn denied_payment_is_audited_and_chain_verifies() {
    let action = Action::new("pay")
        .with_param("amount", "500")
        .with_param("approved", "true"); // forged flag must not unlock T4
    let decision = decide(&action);
    assert!(!decision.allowed);
    assert!(decision.needs_approval);
    assert_eq!(decision.tier, Tier::T4);

    let mut log = AuditChain::new();
    log.append(
        "2026-12-26T10:00:00Z",
        format!("pay decision allowed={} tier={}", decision.allowed, decision.tier),
    )
    .unwrap();
    assert!(log.verify().ok);

    let anchor = log.anchor_hmac(b"test-anchor-key");
    assert!(log.verify_anchor(b"test-anchor-key", &anchor));
}

#[test]
fn every_python_kind_maps_to_the_same_tier() {
    // Parity table with TIER_KINDS in sarix/policy.py.
    let cases: &[(&str, Tier, bool)] = &[
        ("file_find", Tier::T0, true),
        ("file_read", Tier::T0, true),
        ("file_list", Tier::T0, true),
        ("web_fetch", Tier::T0, true),
        ("web_extract", Tier::T0, true),
        ("file_write", Tier::T1, true),
        ("file_rename", Tier::T1, true),
        ("mail_draft", Tier::T1, true),
        ("mail_send", Tier::T2, false),
        ("message_send", Tier::T2, false),
        ("file_delete", Tier::T3, false),
        ("pay", Tier::T4, false),
        ("purchase", Tier::T4, false),
        ("secret_read", Tier::T5, false),
        ("audit_delete", Tier::T5, false),
        ("policy_change", Tier::T5, false),
    ];
    for (kind, tier, allowed) in cases {
        let d = decide(&Action::new(*kind));
        assert_eq!(d.tier, *tier, "{kind}");
        assert_eq!(d.allowed, *allowed, "{kind}");
    }
}

#[test]
fn sha256_known_vector() {
    // Verified against Python hashlib.sha256(b"sarix").
    assert_eq!(sha256_hex(b"sarix"), "54be5e3c7f6e327254f91de21f7b743b546f946a34d495af8912f00183f0285a");
}
