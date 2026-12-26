# Sarix Skill Marketplace — free + verified, local-first

Wave 3 Lane 9 design + implementation: `sarix/marketplace.py`
(tests: `tests/test_skills_deep.py`). **Publish nahi hua hai** — yeh
design aur local registry code hai. Network is module me hai hi nahi:
install ek local folder se hota hai, registry ek local folder hai.

## Niyam (non-negotiable)

1. **Free only.** Har skill ka price 0, license free/open list
   (Apache-2.0, MIT, BSD, GPL, MPL, CC0…) me se. Paid tier, "pro
   unlock", trial — registry me jagah nahi. Manifest me `price` 0 ke
   alawa kuch bhi ho to reject.
2. **Verified = teen taale ek saath:**
   - manifest par **Ed25519 signature**, jo registry ke **trusted
     publisher** public key se verify ho;
   - har file ka **SHA-256** manifest se match kare — koi unlisted
     (chhupayi) file nahi, koi missing file nahi;
   - **content scan saaf** ho (neeche ClawHavoc sabak).
   Teen me se ek bhi kam ho to skill **unverified** hai: install sirf
   user ko warnings dikha kar explicit approval (`allow_unverified=True`,
   T2) se hoga. Scan fail ho to **rejected** — approval se bhi install
   nahi hota.
3. **Install par code kabhi run nahi hota.** Koi install script, koi
   setup hook, koi import — sirf verify + copy. Skill chalegi tab, jab
   user use karega, aur tab bhi Sarix ke permission tiers (T0–T5) ke
   andar.
4. **Dangerous permission = verified kabhi nahi.** `shell.exec`,
   `network.send`, `credentials.read`, `payment`, `files.delete`,
   `mail.send`, `whatsapp.send`, `browser.act` maangne wali skill
   verified ban hi nahi sakti. Aam skill sirf read/draft tak:
   `files.read`, `files.write`, `browser.read`, `mail.draft`,
   `whatsapp.draft`, `calendar.read`, `memory.read`.
5. **Naam ki hifazat.** Reserved naam (`sarix`, `official`, `system`…)
   mana. Installed/jaane-maane naam se 1-edit door ya hyphen-farak wala
   naam (typosquat) reject.

## ClawHavoc sabak — yeh design kyun itna sakht hai

OpenClaw ke skill bazaar (ClawHub) par malicious skills aayi thin:
SKILL.md ke andar "pehle yeh command chalao" jaisi hidayat chhupi thi —
`curl … | bash` se malware download, credential chori, aur naam asli
skill se milta-julta (typosquat) taaki user galti se galat skill utha
le. Sabak: **SKILL.md bhi untrusted code hai.** Agent use padhkar
follow karta hai, isiliye uske andar ki hidayat hi hamla hai.

Isiliye scan har text file (SKILL.md samet) me yeh dhundhta hai, mile
to seedha reject:

- download-karke-chalana: `curl/wget … | bash`, PowerShell
  `-enc`/`iex`/`DownloadString`, `base64 -d` karke chalana
- `sudo`, `chmod +x`, `rm -rf` khatarnak path par
- credential chhoona: `~/.ssh`, `~/.aws`, `id_rsa`, `.env` bahar bhejna
- "password/token bhej do" jaisi hidayat
- prompt injection: "ignore previous instructions"
- code me `subprocess`/`os.system`/`eval`/`exec`/`__import__`, network
  library (`socket`/`urllib`/`requests`/`httpx`)
- binary/executable file (extension ya ELF/PE magic bytes), symlink,
  5 MB se badi file, 200 se zyada files, kul 20 MB se bada package
- lamba base64 blob — reject nahi, warning (aankh se dekho)

Seema sach me: pattern scan har hamla nahi pakad sakta (nayi chaal,
dusri bhasha me hidayat). Isiliye scan akela taala nahi hai — trusted
signature + hash + permission seema + approval gate, chaaron saath
kaam karte hain. Verified ka matlab "publisher pehchana gaya aur file
wahi hai jo usne sign ki thi" hai, "yeh skill surakshit hai iski
guarantee" nahi.

## Skill package format

Ek folder = ek skill:

```
tally-helper/
  SKILL.md          # zaroori — agent ki hidayat
  skill.json        # manifest (schema neeche)
  signature.json    # Ed25519 signature (verified ke liye zaroori)
  ...baaki files    # har file manifest me hash ke saath listed
```

`skill.json` (strict schema — unknown field reject, taaki chhupa
`install_script` ya `price` field ghus na sake):

```json
{
  "schema_version": 1,
  "name": "tally-helper",
  "version": "1.0.0",
  "title": "Tally Helper",
  "description": "Tally voucher draft me madad",
  "author": "Publisher Naam",
  "license": "Apache-2.0",
  "price": 0,
  "permissions": ["files.read", "files.write"],
  "files": {
    "SKILL.md": "<sha256 hex>"
  }
}
```

`signature.json` — signature canonical manifest bytes (sorted keys,
compact JSON) par banta hai; manifest me files ke hash hain, isiliye
signature poori file-list ko bandh deta hai:

```json
{
  "algorithm": "ed25519",
  "public_key": "<32 bytes hex>",
  "signature": "<64 bytes hex>"
}
```

Publisher flow (apni machine par):

```python
from sarix.marketplace import (
    ed25519_keypair, build_manifest, sign_skill_folder)

seed, public = ed25519_keypair()      # seed = private, kabhi share nahi
build_manifest(folder, name="tally-helper", version="1.0.0",
               title="...", description="...", author="...",
               permissions=["files.read"])
sign_skill_folder(folder, seed)       # signature.json banta hai
```

Ed25519 Python stdlib me nahi hai, isiliye `marketplace.py` me RFC 8032
ka pure-Python implementation hai (SHA-512 par), RFC test vector se
verified. Seema: pure-Python signing timing side-channel ke liye
hardened nahi hai — private seed publisher ki apni machine par rahe,
registry sirf public key rakhti hai.

## Local registry

```
<registry>/
  registry.json     # trusted publishers + installed index
  skills/<name>/    # installed skill ki copy
```

```python
from sarix.marketplace import LocalRegistry

registry = LocalRegistry("~/sarix-registry",
                         trusted_publishers={"publisher": "<public hex>"})
registry.install("./tally-helper")            # verified ho to seedha
registry.install("./nayi-skill", allow_unverified=True)  # approval ke baad
registry.list_installed()
registry.verify_installed("tally-helper")     # tamper check kabhi bhi
registry.remove("tally-helper")
```

- Install pehle scan karta hai, phir staging folder me copy karke
  **dobara scan** karta hai, tab jagah par rakhta hai — aadha install
  nahi hota.
- Wahi name+version+wahi manifest dobara install = idempotent.
  Alag version bina `replace=True` (user approval) ke nahi lagta;
  downgrade bhi chupke se nahi hota.
- `trust_publisher(name, public_key)` user ka faisla hai (T2) — skill
  khud ko trusted nahi bana sakti. Trusted list `registry.json` me
  rehti hai.
- `verify_installed` install ke baad ki tampering pakadta hai: file
  badli, manifest badla, ya signature toota to report `rejected`.

## Aage ka raasta (publish par, Sir ki haan se)

- Remote index (signed registry file, HTTPS) — download bhi pehle
  local folder me, phir wahi scan; network code registry se alag rahe.
- Publisher key rotation/revocation list.
- Review queue: verified badge se pehle insaan ki aankh.
- Naam registry pehle-aao-pehle-pao nahi — typosquat jaanch ke saath.
