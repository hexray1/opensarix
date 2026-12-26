//! Append-only audit log with a SHA-256 hash chain — Rust counterpart of
//! `sarix/audit.py`, plus an HMAC anchor.
//!
//! Every entry carries `prev_hash` (the hash of the previous entry, or
//! 64 zeroes for the first) and its own `hash` = SHA-256 over the
//! canonical JSON of `{seq, ts, event, prev_hash}` (keys sorted,
//! `(",", ":")` separators — the same canonical form the Python
//! implementation hashes, with `event` as a string here instead of a
//! nested object). Editing, deleting or reordering any earlier entry
//! breaks every link after it, and [`AuditChain::verify`] reports the
//! first broken entry.
//!
//! This makes tampering *detectable*; it does not make the log
//! tamper-proof against someone who can rewrite the whole log and
//! recompute the chain. For that, anchor the head hash externally —
//! [`AuditChain::anchor_hmac`] produces an HMAC-SHA256 of the head hash
//! under a key the log writer does not control, so a rewritten chain
//! will not match a previously recorded anchor.
//!
//! Safety properties (mirroring audit.py):
//! - secret-shaped values in events are masked before hashing/storage;
//! - appending to a chain that does not verify is refused (fail closed).

use crate::policy::mask_secrets;
use crate::sha256::{constant_time_eq, hmac_sha256, sha256_hex, to_hex};
use std::fmt;
use std::fs::OpenOptions;
use std::io::{self, Write};
use std::path::Path;

/// `prev_hash` of the first entry: 64 zeroes.
pub const GENESIS_HASH: &str =
    "0000000000000000000000000000000000000000000000000000000000000000";

/// One stored audit entry.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Entry {
    /// 1-based sequence number.
    pub seq: u64,
    /// Caller-supplied timestamp string (ISO-8601 UTC recommended).
    /// The core owns the clock; this crate stays deterministic.
    pub ts: String,
    /// Event payload text, secret-masked before storage.
    pub event: String,
    pub prev_hash: String,
    pub hash: String,
}

/// Result of [`AuditChain::verify`], mirroring Python's
/// `{"ok": bool, "count": int, "broken_at": int | None}`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct VerifyReport {
    pub ok: bool,
    pub count: usize,
    /// 1-based seq of the first entry that fails verification.
    pub broken_at: Option<u64>,
}

#[derive(Debug)]
pub enum AuditError {
    /// The existing chain does not verify; refusing to extend it.
    ChainBroken { broken_at: u64 },
    /// A JSONL line could not be parsed.
    Parse { line: usize, message: String },
    Io(io::Error),
}

impl fmt::Display for AuditError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            AuditError::ChainBroken { broken_at } => write!(
                f,
                "audit chain broken at entry {broken_at}; refusing to append"
            ),
            AuditError::Parse { line, message } => {
                write!(f, "audit log line {line}: {message}")
            }
            AuditError::Io(e) => write!(f, "audit log io error: {e}"),
        }
    }
}

impl std::error::Error for AuditError {}

impl From<io::Error> for AuditError {
    fn from(e: io::Error) -> Self {
        AuditError::Io(e)
    }
}

/// JSON-escape a string (without the surrounding quotes), matching
/// Python `json.dumps(..., ensure_ascii=False)` for the characters it
/// escapes: quote, backslash and control characters.
fn json_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

/// Canonical JSON hashed for an entry: keys sorted
/// (event, prev_hash, seq, ts), compact separators.
fn canonical_payload(seq: u64, ts: &str, event: &str, prev_hash: &str) -> String {
    format!(
        "{{\"event\":\"{}\",\"prev_hash\":\"{}\",\"seq\":{},\"ts\":\"{}\"}}",
        json_escape(event),
        json_escape(prev_hash),
        seq,
        json_escape(ts)
    )
}

fn entry_hash(seq: u64, ts: &str, event: &str, prev_hash: &str) -> String {
    sha256_hex(canonical_payload(seq, ts, event, prev_hash).as_bytes())
}

/// An in-memory hash-chained audit log. Persist with
/// [`AuditChain::to_jsonl`] / [`AuditChain::append_to_file`], restore
/// with [`AuditChain::from_jsonl`] / [`AuditChain::load_file`].
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct AuditChain {
    entries: Vec<Entry>,
}

impl AuditChain {
    pub fn new() -> Self {
        AuditChain {
            entries: Vec::new(),
        }
    }

    pub fn entries(&self) -> &[Entry] {
        &self.entries
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    /// Hash of the last entry, or [`GENESIS_HASH`] when empty.
    pub fn head_hash(&self) -> &str {
        self.entries
            .last()
            .map(|e| e.hash.as_str())
            .unwrap_or(GENESIS_HASH)
    }

    /// Append `event` at timestamp `ts` and return the stored entry.
    /// The event is secret-masked before it is hashed or stored.
    /// Refuses (fail closed) if the existing chain does not verify.
    pub fn append(&mut self, ts: impl Into<String>, event: impl Into<String>) -> Result<Entry, AuditError> {
        let report = self.verify();
        if !report.ok {
            return Err(AuditError::ChainBroken {
                broken_at: report.broken_at.unwrap_or(0),
            });
        }
        let seq = self.entries.len() as u64 + 1;
        let ts = ts.into();
        let event = mask_secrets(&event.into());
        let prev_hash = self.head_hash().to_string();
        let hash = entry_hash(seq, &ts, &event, &prev_hash);
        let entry = Entry {
            seq,
            ts,
            event,
            prev_hash,
            hash,
        };
        self.entries.push(entry.clone());
        Ok(entry)
    }

    /// Check the whole chain. An empty chain is valid:
    /// `{ ok: true, count: 0, broken_at: None }`.
    pub fn verify(&self) -> VerifyReport {
        let mut prev_hash: &str = GENESIS_HASH;
        for (index, entry) in self.entries.iter().enumerate() {
            let expected_seq = index as u64 + 1;
            if entry.seq != expected_seq
                || entry.prev_hash != prev_hash
                || entry.hash != entry_hash(entry.seq, &entry.ts, &entry.event, &entry.prev_hash)
            {
                return VerifyReport {
                    ok: false,
                    count: self.entries.len(),
                    broken_at: Some(expected_seq),
                };
            }
            prev_hash = &entry.hash;
        }
        VerifyReport {
            ok: true,
            count: self.entries.len(),
            broken_at: None,
        }
    }

    /// HMAC-SHA256 anchor over the head hash and entry count, hex.
    /// Record this outside the log (another machine, a signed note);
    /// a rewritten chain will not reproduce it without the key.
    pub fn anchor_hmac(&self, key: &[u8]) -> String {
        let message = format!("sarix-audit-anchor:{}:{}", self.entries.len(), self.head_hash());
        to_hex(&hmac_sha256(key, message.as_bytes()))
    }

    /// Constant-time check of a previously recorded anchor.
    pub fn verify_anchor(&self, key: &[u8], expected_hex: &str) -> bool {
        constant_time_eq(self.anchor_hmac(key).as_bytes(), expected_hex.as_bytes())
    }

    /// Serialize as JSON Lines, one canonical entry object per line
    /// (keys sorted: event, hash, prev_hash, seq, ts).
    pub fn to_jsonl(&self) -> String {
        let mut out = String::new();
        for e in &self.entries {
            out.push_str(&format!(
                "{{\"event\":\"{}\",\"hash\":\"{}\",\"prev_hash\":\"{}\",\"seq\":{},\"ts\":\"{}\"}}\n",
                json_escape(&e.event),
                json_escape(&e.hash),
                json_escape(&e.prev_hash),
                e.seq,
                json_escape(&e.ts)
            ));
        }
        out
    }

    /// Parse JSON Lines produced by [`AuditChain::to_jsonl`]. Parsing
    /// does not verify the chain — call [`AuditChain::verify`] (or use
    /// [`AuditChain::load_file`], which the caller should verify too).
    /// Malformed lines are an error, never silently skipped.
    pub fn from_jsonl(text: &str) -> Result<AuditChain, AuditError> {
        let mut entries = Vec::new();
        for (index, line) in text.lines().enumerate() {
            if line.trim().is_empty() {
                continue;
            }
            entries.push(parse_entry_line(line, index + 1)?);
        }
        Ok(AuditChain { entries })
    }

    /// Append one entry to a JSONL file on disk: loads and verifies the
    /// existing file first (missing file = empty chain), refuses to
    /// extend a broken chain, then appends the new line and fsyncs.
    /// On Unix the file is created with mode 0o600.
    pub fn append_to_file(
        path: &Path,
        ts: impl Into<String>,
        event: impl Into<String>,
    ) -> Result<Entry, AuditError> {
        let mut chain = if path.exists() {
            AuditChain::from_jsonl(&std::fs::read_to_string(path)?)?
        } else {
            AuditChain::new()
        };
        let entry = chain.append(ts, event)?;
        let line = format!(
            "{{\"event\":\"{}\",\"hash\":\"{}\",\"prev_hash\":\"{}\",\"seq\":{},\"ts\":\"{}\"}}\n",
            json_escape(&entry.event),
            json_escape(&entry.hash),
            json_escape(&entry.prev_hash),
            entry.seq,
            json_escape(&entry.ts)
        );
        let mut opts = OpenOptions::new();
        opts.create(true).append(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        let mut file = opts.open(path)?;
        file.write_all(line.as_bytes())?;
        file.sync_all()?;
        Ok(entry)
    }

    /// Load a JSONL audit file. A missing file is an empty chain.
    pub fn load_file(path: &Path) -> Result<AuditChain, AuditError> {
        if !path.exists() {
            return Ok(AuditChain::new());
        }
        AuditChain::from_jsonl(&std::fs::read_to_string(path)?)
    }
}

/// Extract a `"key":"value"` string field from a flat JSON object line,
/// handling the escapes [`json_escape`] produces.
fn extract_string_field(line: &str, key: &str) -> Option<String> {
    let needle = format!("\"{key}\":\"");
    let start = line.find(&needle)? + needle.len();
    let mut out = String::new();
    let mut chars = line[start..].chars();
    loop {
        match chars.next()? {
            '"' => return Some(out),
            '\\' => match chars.next()? {
                '"' => out.push('"'),
                '\\' => out.push('\\'),
                '/' => out.push('/'),
                'n' => out.push('\n'),
                'r' => out.push('\r'),
                't' => out.push('\t'),
                'b' => out.push('\u{08}'),
                'f' => out.push('\u{0c}'),
                'u' => {
                    let hex: String = chars.by_ref().take(4).collect();
                    let code = u32::from_str_radix(&hex, 16).ok()?;
                    out.push(char::from_u32(code)?);
                }
                _ => return None,
            },
            c => out.push(c),
        }
    }
}

fn extract_seq(line: &str) -> Option<u64> {
    let needle = "\"seq\":";
    let start = line.find(needle)? + needle.len();
    let digits: String = line[start..]
        .chars()
        .take_while(|c| c.is_ascii_digit())
        .collect();
    digits.parse().ok()
}

fn parse_entry_line(line: &str, line_no: usize) -> Result<Entry, AuditError> {
    let err = |message: &str| AuditError::Parse {
        line: line_no,
        message: message.to_string(),
    };
    Ok(Entry {
        seq: extract_seq(line).ok_or_else(|| err("missing or invalid seq"))?,
        ts: extract_string_field(line, "ts").ok_or_else(|| err("missing ts"))?,
        event: extract_string_field(line, "event").ok_or_else(|| err("missing event"))?,
        prev_hash: extract_string_field(line, "prev_hash")
            .ok_or_else(|| err("missing prev_hash"))?,
        hash: extract_string_field(line, "hash").ok_or_else(|| err("missing hash"))?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample_chain() -> AuditChain {
        let mut chain = AuditChain::new();
        chain.append("2026-12-26T00:00:00Z", "core started").unwrap();
        chain
            .append("2026-12-26T00:01:00Z", "file_read notes.txt allowed T0")
            .unwrap();
        chain
            .append("2026-12-26T00:02:00Z", "mail_send blocked T2 approval")
            .unwrap();
        chain
    }

    #[test]
    fn empty_chain_verifies() {
        let chain = AuditChain::new();
        assert_eq!(
            chain.verify(),
            VerifyReport {
                ok: true,
                count: 0,
                broken_at: None
            }
        );
        assert_eq!(chain.head_hash(), GENESIS_HASH);
    }

    #[test]
    fn append_links_and_verifies() {
        let chain = sample_chain();
        let report = chain.verify();
        assert!(report.ok && report.count == 3 && report.broken_at.is_none());
        assert_eq!(chain.entries()[0].prev_hash, GENESIS_HASH);
        assert_eq!(chain.entries()[1].prev_hash, chain.entries()[0].hash);
        assert_eq!(chain.entries()[2].seq, 3);
        assert_eq!(chain.head_hash(), chain.entries()[2].hash);
    }

    #[test]
    fn tampering_is_detected_at_first_broken_entry() {
        let mut chain = sample_chain();
        chain.entries[1].event = "file_delete everything".to_string();
        let report = chain.verify();
        assert!(!report.ok);
        assert_eq!(report.broken_at, Some(2));
    }

    #[test]
    fn reordering_is_detected() {
        let mut chain = sample_chain();
        chain.entries.swap(0, 1);
        assert!(!chain.verify().ok);
    }

    #[test]
    fn append_refuses_broken_chain() {
        let mut chain = sample_chain();
        chain.entries[0].hash = "f".repeat(64);
        match chain.append("2026-12-26T00:03:00Z", "more") {
            Err(AuditError::ChainBroken { broken_at }) => assert_eq!(broken_at, 1),
            other => panic!("expected ChainBroken, got {other:?}"),
        }
    }

    #[test]
    fn secrets_are_masked_before_storage() {
        let mut chain = AuditChain::new();
        let entry = chain
            .append("2026-12-26T00:00:00Z", "login api_key=supersecretvalue")
            .unwrap();
        assert!(!entry.event.contains("supersecretvalue"));
        assert!(entry.event.contains("***REDACTED***"));
        assert!(chain.verify().ok);
    }

    #[test]
    fn hmac_anchor_roundtrip_and_tamper() {
        let chain = sample_chain();
        let anchor = chain.anchor_hmac(b"anchor-key");
        assert!(chain.verify_anchor(b"anchor-key", &anchor));
        assert!(!chain.verify_anchor(b"wrong-key", &anchor));

        // A rewritten chain (same length, different history) fails.
        let mut forged = AuditChain::new();
        forged.append("2026-12-26T00:00:00Z", "nothing happened").unwrap();
        forged.append("2026-12-26T00:01:00Z", "nothing happened").unwrap();
        forged.append("2026-12-26T00:02:00Z", "nothing happened").unwrap();
        assert!(forged.verify().ok); // internally consistent...
        assert!(!forged.verify_anchor(b"anchor-key", &anchor)); // ...but not anchored
    }

    #[test]
    fn jsonl_roundtrip_with_escapes() {
        let mut chain = AuditChain::new();
        chain
            .append("2026-12-26T00:00:00Z", "quote \" backslash \\ newline\n tab\t")
            .unwrap();
        chain.append("2026-12-26T00:01:00Z", "plain").unwrap();
        let text = chain.to_jsonl();
        let loaded = AuditChain::from_jsonl(&text).unwrap();
        assert_eq!(loaded, chain);
        assert!(loaded.verify().ok);
    }

    #[test]
    fn jsonl_malformed_line_errors() {
        assert!(AuditChain::from_jsonl("not json\n").is_err());
        assert!(AuditChain::from_jsonl("{\"seq\":1}\n").is_err());
    }
}
