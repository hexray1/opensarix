# Sarix Crypto — construction, seema, migration (Wave 3, Lane 4)

Sach pehle: **yeh AES nahi hai, SQLCipher nahi hai, "bank-grade" bilkul
nahi hai.** Yeh ek AEAD-*equivalent shape* wali custom construction hai
jo Python standard library ke primitives se bani hai, kyunki:

- Checked 2026-12-26 on this machine: `cryptography`, `nacl` (PyNaCl)
  aur `Crypto` (PyCryptodome) — teeno **not installed** hain.
- Sarix ka zero-dependency rule hai; bina approval koi dependency add
  nahi hoti.

**Wave 4 ka plan:** SQLCipher (memory DB ke liye) / real AEAD library
(`cryptography` AES-GCM ya ChaCha20-Poly1305) jab dependency approve
ho. Envelope format versioned hai taaki purane box pehchane ja sakein
aur migrate ho sakein. `sarix.crypto_box.backend_info()` runtime par
bata deta hai ki koi AEAD library available hai ya nahi — lekin library
milne par bhi switch chup-chaap nahi hoga, woh Wave 4 ka deliberate
change hoga.

## Construction (`sarix/crypto_box.py`)

| Hissa | Kya hai |
|---|---|
| Key derivation | PBKDF2-HMAC-SHA256, 600,000 iterations (OWASP), har box ke liye fresh random 16-byte salt |
| Subkeys | HKDF-Expand (RFC 5869, HMAC-SHA256) — enc / MAC / sign ke liye alag `info` label, ek key do kaam kabhi nahi |
| Encryption | HMAC-SHA256 counter-mode keystream: block *i* = `HMAC(enc_key, domain ‖ nonce ‖ i)`, plaintext se XOR; har seal par fresh random 16-byte (128-bit) nonce |
| Authentication | Encrypt-then-MAC: `HMAC-SHA256(mac_key, domain ‖ len(header) ‖ header ‖ len(aad) ‖ aad ‖ len(ciphertext) ‖ ciphertext)`, `hmac.compare_digest` se verify, **decrypt se pehle** |
| AAD | Caller ka associated data (store nahi hota, encrypt nahi hota) MAC me bandha hai — galat/missing AAD = authentication fail. Box ko uske context se bandhne ke liye |
| Error | Galat passphrase aur tampering — ek hi error (`BoxAuthenticationError`), attacker ko pata nahi chalta kaunsa hua |

HMAC-as-PRF counter mode + encrypt-then-MAC theory me sound hai *agar*
nonce kabhi reuse na ho (random 128-bit nonce se reuse negligible hai)
aur implementation sahi ho. Phir bhi yeh **custom construction hai,
vetted/audited AEAD nahi** — isiliye upar wali seema har jagah likhi hai.

### Wave 2 (`crypto_store.py`) se kya behtar hua

1. HKDF domain-separated subkeys, sign key alag.
2. Har keystream block me domain separation.
3. Length-prefixed MAC framing — field-boundary ambiguity khatm.
4. AAD binding (box transplant rokta hai; `BoxKV` apna AAD use karta hai).
5. **Signed audit anchor** — Wave 2 anchor unsigned tha, koi bhi forge
   kar sakta tha; ab passphrase ke bina forge/edit nahi hota.
6. Wave 2 store se migration ka raasta (`migrate_crypto_store`).

Wave 2 file/code chhua nahi gaya — purane tests waise ke waise pass hote
hain, migration opt-in hai.

## Signed audit anchor

```python
from sarix.crypto_box import sign_audit_anchor, verify_signed_audit_anchor

anchor = sign_audit_anchor("audit.log", passphrase,
                           anchor_path="anchor.json")   # 0o600, atomic
result = verify_signed_audit_anchor("audit.log", "anchor.json", passphrase)
# result = {"ok": bool, "count": ..., "head": ...,
#           "anchored_count": ..., "anchored_head": ..., "reason": ...}
```

- Sign karne se pehle chain verify hoti hai; tooti chain sign karne se
  inkaar (tampered history launder nahi hogi).
- Verify me **signature pehle** check hoti hai (constant-time): forged
  ya edited anchor (count/head/timestamp badla) aur galat passphrase
  dono signature mismatch par fail.
- Phir chain end-to-end verify, truncation check, aur anchored position
  par head match — poori history rewrite karke self-consistent chain
  recompute karne par bhi head mismatch pakda jata hai.
- Log anchor ke baad badh sakta hai (growth ok hai).

Anchor ko attacker ki pahunch se bahar rakho (dusra device, git commit,
printed note) — signature + separation dono milkar hi security value hai.

## Encrypted KV + migration

```python
from sarix.crypto_box import BoxKV, migrate_crypto_store

store = BoxKV("secrets.boxkv", passphrase)   # Wave 3 box par KV
store.put("note", {"text": "hello"})

# Wave 2 CryptoStore -> Wave 3 BoxKV (purani file chhui nahi jati)
result = migrate_crypto_store("old.sarix", "new.boxkv", passphrase)
# result = {"migrated_keys": N, "new_path": "..."}
```

Migration: purana store khulta hai (galat passphrase = kuch write nahi
hota), saari keys naye `BoxKV` me copy hoti hain (chaaho to
`new_passphrase=` se nayi passphrase par), phir naya file dobara khol
kar har key/value verify hota hai. Destination pehle se exist kare to
overwrite se inkaar. Purani file delete karna caller ka explicit faisla
hai, verify ke baad hi.

## Seema (limits) — pura sach

- **Passphrase entropy hi ceiling hai.** PBKDF2 memory-hard nahi hai
  (scrypt/Argon2 jaisa nahi): file chori + kamzor passphrase = offline
  brute-force, bas dheere. Lambi random passphrase use karo (minimum
  12 bytes enforce hota hai, woh kaafi nahi hai — random lambi rakho).
- **Forward secrecy nahi:** passphrase leak = saare box (purane + naye)
  decrypt, aur signed anchor forge bhi ho sakta hai.
- **Rollback detect nahi hota** box/KV file ke liye: purani valid copy
  se replace ya delete — file akeli bata nahi sakti. Signed anchor sirf
  audit log ki rewrite/truncation pakadta hai, woh bhi tab jab anchor
  attacker ki pahunch se bahar ho aur passphrase secret rahe.
- Plaintext/derived keys process memory me rehte hain; Python memory
  zeroisation ki guarantee nahi deta; side-channel resistance ka koi
  daava nahi.
- Ciphertext length = plaintext length leak hota hai (padding nahi hai);
  file existence/access timing dikhta hai. `BoxKV` me key *names* chhupe
  rehte hain (poora map ek blob).
- Single writer: ek process ek store file ka malik; concurrent writers
  ek dusre ko overwrite kar sakte hain (last save wins).
- `sarix/memory.py` ki SQLite DB isse encrypt **nahi** hoti — woh plain
  SQLite (0o600) hai Wave 4 SQLCipher tak.
- Passphrase/keys kabhi print/log/return/`repr`/exception me nahi aate.

## Tests

`tests/test_crypto_box.py` — roundtrip (empty/unicode/multi-block),
galat key fail, tamper (ciphertext/MAC/nonce/salt/iterations/header),
AAD binding, 50 seal me nonce+salt+ciphertext sab alag, BoxKV roundtrip
+ 0o600, Wave 2 migration (purani file untouched, overwrite refusal,
galat passphrase par kuch write nahi), signed anchor sign+verify,
growth ok, galat passphrase, forged/edited anchor, truncation, full
history rewrite, tooti chain sign refusal.
