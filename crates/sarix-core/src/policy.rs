//! Sarix safety policy engine — Rust port of `sarix/policy.py`.
//!
//! The policy layer is never paywalled and never optional: every action
//! the core wants to execute is classified into a tier first, and only
//! T0/T1 actions may run automatically.
//!
//! | Tier | Meaning                                   | Decision                          |
//! |------|-------------------------------------------|-----------------------------------|
//! | T0   | read / find / list / fetch                | auto-allowed                      |
//! | T1   | reversible write / rename / draft         | auto-allowed                      |
//! | T2   | send mail / message                       | human approval required           |
//! | T3   | delete a file                             | human approval required           |
//! | T4   | pay / payment                             | NEVER auto-allowed                |
//! | T5   | read secrets / delete audit / change policy | blocked outright, no unlock     |
//!
//! Unknown or malformed actions fail closed: `allowed = false`,
//! `needs_approval = true`, tier T3 (the most conservative approval tier).
//!
//! [`decide`] is pure and stateless: it never executes anything, never
//! prompts, and never grants approval itself. In particular an
//! `approved` flag inside the action params is ignored — approval is the
//! core's job, given explicitly by a human, outside this function. That
//! is the hard rule: **send / delete / pay are never allowed without
//! approval**, no matter what the params claim.

use std::collections::BTreeMap;
use std::fmt;

/// Action tier, T0 (safest) through T5 (blocked outright).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Tier {
    T0,
    T1,
    T2,
    T3,
    T4,
    T5,
}

impl Tier {
    /// `"T0"` .. `"T5"`, matching the Python implementation's strings.
    pub fn as_str(&self) -> &'static str {
        match self {
            Tier::T0 => "T0",
            Tier::T1 => "T1",
            Tier::T2 => "T2",
            Tier::T3 => "T3",
            Tier::T4 => "T4",
            Tier::T5 => "T5",
        }
    }
}

impl fmt::Display for Tier {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// An action the core wants to execute. Mirrors the Python dict shape
/// `{"kind": str, "params": dict, "description": str}`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Action {
    pub kind: String,
    pub params: BTreeMap<String, String>,
    pub description: String,
}

impl Action {
    pub fn new(kind: impl Into<String>) -> Self {
        Action {
            kind: kind.into(),
            params: BTreeMap::new(),
            description: String::new(),
        }
    }

    pub fn with_param(mut self, key: impl Into<String>, value: impl Into<String>) -> Self {
        self.params.insert(key.into(), value.into());
        self
    }

    pub fn with_description(mut self, description: impl Into<String>) -> Self {
        self.description = description.into();
        self
    }
}

/// The policy verdict for an [`Action`]. Mirrors the Python dict shape
/// `{"allowed": bool, "tier": "T0".."T5", "needs_approval": bool,
/// "reason": str}`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Decision {
    pub allowed: bool,
    pub tier: Tier,
    pub needs_approval: bool,
    pub reason: String,
}

fn decision(allowed: bool, tier: Tier, needs_approval: bool, reason: String) -> Decision {
    Decision {
        allowed,
        tier,
        needs_approval,
        reason,
    }
}

/// Exact kind -> tier mapping. Identical to `TIER_KINDS` in
/// `sarix/policy.py`; keep the two in sync.
pub fn tier_of_kind(kind: &str) -> Option<Tier> {
    Some(match kind {
        // T0 — read-only.
        "file_find" | "file_read" | "file_list" | "web_fetch" | "web_extract" | "read" | "find"
        | "list" | "fetch" | "extract" | "stop" | "noop" => Tier::T0,
        // T1 — reversible write.
        "file_write" | "file_rename" | "mail_draft" | "write" | "rename" | "draft" => Tier::T1,
        // T2 — sends something externally.
        "mail_send" | "message" | "message_send" | "send_message" | "send_mail" => Tier::T2,
        // T3 — deletes.
        "file_delete" | "delete" => Tier::T3,
        // T4 — moves money.
        "pay" | "payment" | "make_payment" | "purchase" | "checkout" => Tier::T4,
        // T5 — secrets / audit / policy.
        "secret_read" | "read_secret" | "audit_delete" | "delete_audit" | "audit_log_delete"
        | "policy_change" | "change_policy" => Tier::T5,
        _ => return None,
    })
}

const PATH_PARAM_KEYS: [&str; 8] = [
    "path",
    "file",
    "filename",
    "target",
    "source",
    "src",
    "dest",
    "destination",
];

/// Split a path into `/`- or `\`-separated components, lowercased.
fn path_components(path: &str) -> Vec<String> {
    path.split(['/', '\\'])
        .filter(|c| !c.is_empty())
        .map(|c| c.to_ascii_lowercase())
        .collect()
}

/// Port of `_SECRET_PATH_RE` in policy.py: well-known credential file
/// names. Deliberately narrow so ordinary files such as
/// `secret-recipe.txt` are unaffected.
fn is_secret_path(path: &str) -> bool {
    let parts = path_components(path);
    let Some(base) = parts.last() else {
        return false;
    };
    // .aws/credentials and .ssh/<anything> (last two components).
    if parts.len() >= 2 {
        let parent = &parts[parts.len() - 2];
        if (parent == ".aws" && base == "credentials") || parent == ".ssh" {
            return true;
        }
    }
    base == ".env"
        || base.starts_with(".env.")
        || base.starts_with("id_rsa")
        || base.starts_with("id_ed25519")
        || base.starts_with("id_ecdsa")
        || base == "credentials"
        || base.starts_with("credentials.")
        || base.ends_with(".pem")
        || base.ends_with(".key")
        || base.ends_with(".p12")
        || base.ends_with(".pfx")
}

/// Port of `_AUDIT_OR_POLICY_PATH_RE` in policy.py.
fn is_audit_or_policy_path(path: &str) -> bool {
    let parts = path_components(path);
    let Some(base) = parts.last() else {
        return false;
    };
    if base == "policy.py" || base == "killswitch" || base.starts_with("killswitch.") {
        return true;
    }
    for stem in ["audit", "audit_log"] {
        for ext in [".log", ".json", ".jsonl", ".txt"] {
            if base == &format!("{stem}{ext}") {
                return true;
            }
        }
    }
    false
}

/// Classify `action` into a [`Decision`]. See the module docs for the
/// tier rules. Send (T2), delete (T3) and pay (T4) always return
/// `allowed = false, needs_approval = true`; T5 returns
/// `allowed = false, needs_approval = false` (no approval unlocks it).
pub fn decide(action: &Action) -> Decision {
    let kind = action.kind.trim().to_ascii_lowercase();
    if kind.is_empty() {
        return decision(
            false,
            Tier::T3,
            true,
            "action has no usable kind; fail-closed, approval required".to_string(),
        );
    }

    // T5 back-door checks on the target path: a nominally-safe action
    // must not become a back door to secrets or to destroying the
    // audit log / policy / kill switch.
    for key in PATH_PARAM_KEYS {
        let Some(value) = action.params.get(key) else {
            continue;
        };
        if value.is_empty() {
            continue;
        }
        if is_secret_path(value)
            && matches!(
                kind.as_str(),
                "file_read" | "read" | "file_write" | "write" | "web_fetch" | "fetch"
            )
        {
            return decision(
                false,
                Tier::T5,
                false,
                format!("{kind} on a credential/secret file is blocked (T5)"),
            );
        }
        if is_audit_or_policy_path(value)
            && matches!(
                kind.as_str(),
                "file_delete" | "delete" | "file_write" | "write" | "file_rename" | "rename"
            )
        {
            return decision(
                false,
                Tier::T5,
                false,
                format!("{kind} on the audit log / policy / kill switch is blocked (T5)"),
            );
        }
    }

    let Some(tier) = tier_of_kind(&kind) else {
        return decision(
            false,
            Tier::T3,
            true,
            format!("unknown action kind {kind:?}; fail-closed, approval required"),
        );
    };

    match tier {
        Tier::T0 => decision(
            true,
            Tier::T0,
            false,
            format!("{kind} is read-only (T0); auto-allowed"),
        ),
        Tier::T1 => decision(
            true,
            Tier::T1,
            false,
            format!("{kind} is a reversible write (T1); auto-allowed"),
        ),
        Tier::T2 => decision(
            false,
            Tier::T2,
            true,
            format!("{kind} sends something externally (T2); human approval required"),
        ),
        Tier::T3 => decision(
            false,
            Tier::T3,
            true,
            format!("{kind} deletes (T3); human approval required"),
        ),
        // Payment is never auto-allowed, whatever the params claim.
        Tier::T4 => decision(
            false,
            Tier::T4,
            true,
            format!(
                "{kind} moves money (T4); never auto-allowed, explicit human approval required"
            ),
        ),
        Tier::T5 => decision(
            false,
            Tier::T5,
            false,
            format!("{kind} touches secrets/audit/policy (T5); blocked, no approval unlocks it"),
        ),
    }
}

/// Stateless policy engine, mirroring Python's `PolicyEngine` class.
#[derive(Debug, Clone, Copy, Default)]
pub struct PolicyEngine;

impl PolicyEngine {
    pub fn new() -> Self {
        PolicyEngine
    }

    pub fn decide(&self, action: &Action) -> Decision {
        decide(action)
    }
}

// ---------------------------------------------------------------------------
// Secret masking (port of mask_secrets in policy.py, regex-free)
// ---------------------------------------------------------------------------

pub const REDACTED: &str = "***REDACTED***";

const SECRET_LABELS: [&str; 16] = [
    "api_key",
    "api-key",
    "apikey",
    "access_token",
    "access-token",
    "auth_token",
    "auth-token",
    "refresh_token",
    "refresh-token",
    "secret_key",
    "secret-key",
    "client_secret",
    "client-secret",
    "password",
    "passwd",
    "private_key",
];

/// Token prefixes whose whole token is redacted wherever it appears.
const TOKEN_PREFIXES: [&str; 10] = [
    "sk-", "rk_live_", "rk_test_", "sk_live_", "sk_test_", "ghp_", "gho_", "ghu_", "ghs_",
    "ghr_",
];

fn is_token_char(c: char) -> bool {
    c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-' | '+' | '/' | '=')
}

/// Return `text` with API keys / passwords / tokens hidden. Labels are
/// kept (`api_key=***REDACTED***`) so logs stay readable; only the
/// secret value is removed. Ordinary text is returned unchanged.
///
/// This is a hand-written scanner (no regex crate): PEM blocks, bearer
/// tokens, labelled `key=value` / `key: value` assignments, and
/// well-known token shapes (OpenAI/Stripe/GitHub/Slack/Google/AWS/JWT).
/// It mirrors the Python patterns but is not byte-identical to them.
pub fn mask_secrets(text: &str) -> String {
    let mut out = mask_pem_blocks(text);
    out = mask_labelled(&out);
    out = mask_bearer(&out);
    out = mask_token_shapes(&out);
    out
}

fn mask_pem_blocks(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    loop {
        let Some(begin) = rest.find("-----BEGIN ") else {
            out.push_str(rest);
            return out;
        };
        let after_begin = &rest[begin..];
        if !after_begin.contains("PRIVATE KEY-----") {
            out.push_str(rest);
            return out;
        }
        let Some(end_marker) = after_begin.find("-----END ") else {
            out.push_str(&rest[..begin]);
            out.push_str(REDACTED);
            return out;
        };
        let end_tail = &after_begin[end_marker..];
        let Some(close) = end_tail.find("-----") else {
            out.push_str(&rest[..begin]);
            out.push_str(REDACTED);
            return out;
        };
        // close is the first "-----" of "-----END ...-----"; skip past
        // the full END line's trailing dashes.
        let end_line_end = end_marker + close + 5;
        let tail = &after_begin[end_line_end..];
        let skip = tail
            .find("-----")
            .map(|i| i + 5)
            .unwrap_or(tail.len());
        out.push_str(&rest[..begin]);
        out.push_str(REDACTED);
        rest = &after_begin[end_line_end + skip..];
    }
}

fn mask_labelled(text: &str) -> String {
    let lower = text.to_ascii_lowercase();
    let mut out = String::with_capacity(text.len());
    let mut i = 0usize;
    let bytes = text.as_bytes();
    while i < text.len() {
        let mut matched: Option<usize> = None; // end of label+separator
        for label in SECRET_LABELS.into_iter().chain(["secret", "token", "pwd"]) {
            if lower[i..].starts_with(label) {
                // Word boundary before the label.
                if i > 0 && (bytes[i - 1].is_ascii_alphanumeric() || bytes[i - 1] == b'_') {
                    continue;
                }
                let mut j = i + label.len();
                // Optional quote, spaces, then ':' or '='.
                while j < text.len() && matches!(bytes[j], b' ' | b'\t' | b'"' | b'\'') {
                    j += 1;
                }
                if j < text.len() && (bytes[j] == b':' || bytes[j] == b'=') {
                    j += 1;
                    while j < text.len() && matches!(bytes[j], b' ' | b'\t' | b'"' | b'\'') {
                        j += 1;
                    }
                    matched = Some(j);
                    break;
                }
            }
        }
        if let Some(value_start) = matched {
            let mut j = value_start;
            while j < text.len()
                && !matches!(bytes[j], b' ' | b'\t' | b'\n' | b'\r' | b'"' | b'\'' | b',' | b';' | b'}' | b']')
            {
                j += 1;
            }
            if j > value_start {
                out.push_str(&text[i..value_start]);
                out.push_str(REDACTED);
                i = j;
                continue;
            }
        }
        // Advance one UTF-8 char.
        let ch_len = text[i..].chars().next().map(|c| c.len_utf8()).unwrap_or(1);
        out.push_str(&text[i..i + ch_len]);
        i += ch_len;
    }
    out
}

fn mask_bearer(text: &str) -> String {
    let lower = text.to_ascii_lowercase();
    let mut out = String::with_capacity(text.len());
    let mut rest_start = 0usize;
    let mut search_from = 0usize;
    while let Some(rel) = lower[search_from..].find("bearer ") {
        let at = search_from + rel;
        let value_start = at + "bearer ".len();
        let mut j = value_start;
        for (off, c) in text[value_start..].char_indices() {
            if is_token_char(c) {
                j = value_start + off + c.len_utf8();
            } else {
                break;
            }
        }
        if j - value_start >= 8 {
            out.push_str(&text[rest_start..value_start]);
            out.push_str(REDACTED);
            rest_start = j;
            search_from = j;
        } else {
            search_from = value_start;
        }
    }
    out.push_str(&text[rest_start..]);
    out
}

fn mask_token_shapes(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut i = 0usize;
    while i < text.len() {
        let rest = &text[i..];
        let mut redact_len: Option<usize> = None;

        for prefix in TOKEN_PREFIXES {
            if rest.starts_with(prefix) {
                let mut j = prefix.len();
                for (off, c) in rest[prefix.len()..].char_indices() {
                    if c.is_ascii_alphanumeric() || c == '_' || c == '-' {
                        j = prefix.len() + off + c.len_utf8();
                    } else {
                        break;
                    }
                }
                if j - prefix.len() >= 8 {
                    redact_len = Some(j);
                }
                break;
            }
        }
        if redact_len.is_none() && rest.starts_with("github_pat_") {
            let mut j = "github_pat_".len();
            for (off, c) in rest[j..].char_indices() {
                if c.is_ascii_alphanumeric() || c == '_' {
                    j = "github_pat_".len() + off + c.len_utf8();
                } else {
                    break;
                }
            }
            if j - "github_pat_".len() >= 16 {
                redact_len = Some(j);
            }
        }
        if redact_len.is_none() && rest.starts_with("xox") {
            let b = rest.as_bytes();
            if b.len() > 5 && matches!(b[3], b'b' | b'a' | b'p' | b'r' | b's') && b[4] == b'-' {
                let mut j = 5;
                for (off, c) in rest[5..].char_indices() {
                    if c.is_ascii_alphanumeric() || c == '-' {
                        j = 5 + off + c.len_utf8();
                    } else {
                        break;
                    }
                }
                if j - 5 >= 8 {
                    redact_len = Some(j);
                }
            }
        }
        if redact_len.is_none() && rest.starts_with("AIza") {
            let mut j = 4;
            for (off, c) in rest[4..].char_indices() {
                if c.is_ascii_alphanumeric() || c == '_' || c == '-' {
                    j = 4 + off + c.len_utf8();
                } else {
                    break;
                }
            }
            if j - 4 >= 16 {
                redact_len = Some(j);
            }
        }
        if redact_len.is_none() && rest.starts_with("AKIA") {
            let tail: String = rest.chars().take(20).collect();
            if tail.len() == 20
                && tail[4..]
                    .chars()
                    .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit())
            {
                redact_len = Some(20);
            }
        }
        if redact_len.is_none() && rest.starts_with("eyJ") {
            // JWT: three base64url segments separated by dots.
            let mut j = 0;
            for (off, c) in rest.char_indices() {
                if c.is_ascii_alphanumeric() || matches!(c, '_' | '-' | '.') {
                    j = off + c.len_utf8();
                } else {
                    break;
                }
            }
            let candidate = &rest[..j];
            let parts: Vec<&str> = candidate.split('.').collect();
            if parts.len() == 3 && parts.iter().all(|p| p.len() >= 8) {
                redact_len = Some(j);
            }
        }

        if let Some(len) = redact_len {
            out.push_str(REDACTED);
            i += len;
        } else {
            let ch_len = rest.chars().next().map(|c| c.len_utf8()).unwrap_or(1);
            out.push_str(&rest[..ch_len]);
            i += ch_len;
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn t0_t1_auto_allowed() {
        for kind in ["file_read", "web_fetch", "list", "stop"] {
            let d = decide(&Action::new(kind));
            assert!(d.allowed && !d.needs_approval && d.tier == Tier::T0, "{kind}");
        }
        for kind in ["file_write", "rename", "mail_draft"] {
            let d = decide(&Action::new(kind));
            assert!(d.allowed && !d.needs_approval && d.tier == Tier::T1, "{kind}");
        }
    }

    #[test]
    fn send_delete_pay_never_allowed_without_approval() {
        for (kind, tier) in [
            ("mail_send", Tier::T2),
            ("message", Tier::T2),
            ("file_delete", Tier::T3),
            ("delete", Tier::T3),
            ("pay", Tier::T4),
            ("payment", Tier::T4),
            ("checkout", Tier::T4),
        ] {
            // Even a forged approved=true param must not unlock it.
            let action = Action::new(kind).with_param("approved", "true");
            let d = decide(&action);
            assert!(!d.allowed, "{kind} must never auto-allow");
            assert!(d.needs_approval, "{kind} must need approval");
            assert_eq!(d.tier, tier, "{kind}");
        }
    }

    #[test]
    fn t5_blocked_no_unlock() {
        for kind in ["secret_read", "audit_delete", "policy_change"] {
            let d = decide(&Action::new(kind).with_param("approved", "true"));
            assert!(!d.allowed && !d.needs_approval && d.tier == Tier::T5, "{kind}");
        }
    }

    #[test]
    fn unknown_and_empty_fail_closed() {
        for kind in ["", "   ", "launch_missiles", "FILE_READ "] {
            let d = decide(&Action::new(kind));
            if kind == "FILE_READ " {
                // Kinds are trimmed + lowercased, like Python.
                assert!(d.allowed && d.tier == Tier::T0);
            } else {
                assert!(!d.allowed && d.needs_approval && d.tier == Tier::T3, "{kind:?}");
            }
        }
    }

    #[test]
    fn secret_path_backdoor_is_t5() {
        for path in [
            "/home/u/.env",
            ".env.production",
            "~/.ssh/id_rsa",
            "keys/server.pem",
            "credentials.json",
            "/home/u/.aws/credentials",
        ] {
            let d = decide(&Action::new("file_read").with_param("path", path));
            assert_eq!(d.tier, Tier::T5, "{path}");
            assert!(!d.allowed && !d.needs_approval, "{path}");
        }
        // Ordinary lookalike files stay T0.
        let d = decide(&Action::new("file_read").with_param("path", "secret-recipe.txt"));
        assert!(d.allowed && d.tier == Tier::T0);
    }

    #[test]
    fn audit_policy_path_backdoor_is_t5() {
        for (kind, path) in [
            ("file_delete", "audit.log"),
            ("delete", "/var/sarix/audit_log.jsonl"),
            ("file_write", "sarix/policy.py"),
            ("file_rename", "killswitch"),
        ] {
            let d = decide(&Action::new(kind).with_param("path", path));
            assert_eq!(d.tier, Tier::T5, "{kind} {path}");
            assert!(!d.allowed && !d.needs_approval);
        }
        // Reading the audit log is still a normal T0 read.
        let d = decide(&Action::new("file_read").with_param("path", "audit.log"));
        assert!(d.allowed && d.tier == Tier::T0);
    }

    #[test]
    fn mask_secrets_basics() {
        assert_eq!(mask_secrets("hello world"), "hello world");
        assert_eq!(
            mask_secrets("api_key=abc123secret"),
            "api_key=***REDACTED***"
        );
        assert_eq!(
            mask_secrets("Authorization: Bearer abcdefgh12345678"),
            "Authorization: Bearer ***REDACTED***"
        );
        assert_eq!(mask_secrets("key sk-abcdefgh12345678 end"), "key ***REDACTED*** end");
        assert!(!mask_secrets("password: hunter2hunter2").contains("hunter2"));
    }
}
