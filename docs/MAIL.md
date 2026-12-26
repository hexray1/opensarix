# Sarix Mail — Gmail API adapter + SMTP config wizard (Wave 3, Lane 6)

Mail bhejna **Tier T2** action hai: kabhi automatic nahi, hamesha exact
recipient + exact final text par human approval. Do transport hain, dono
par wahi **teen gate** (Wave 2 SMTP se chala aa raha rule):

1. **Config** environment se — secret kabhi code/file/result/error me nahi.
   Config na ho to real send sachha fail, fake `sent` kabhi nahi.
2. **Approval** — policy engine `mail_send` ko T2/needs-approval bole
   (warna fail-closed) **aur** `approve_fn` exact `True` de, ya
   `SARIX_MAIL_APPROVAL_SECRET` se bana HMAC approval token exact message
   fingerprint par valid ho. Message badla = token bekaar.
3. **Explicit `dry_run=False`** — default `dry_run=True` hai; sirf literal
   `False` asli send try karta hai. Dry-run me network bilkul nahi chhoota.

Bcc parameter jaan-bujh kar nahi hai (har recipient approver ko dikhe).
Payment ka koi raasta in modules me nahi hai.

## SMTP config wizard (`sarix/mail_wizard.py`)

Interactive prompts nahi — scriptable CLI. **Password config file me kabhi
nahi**; file sirf env-var ka *naam* rakhti hai. `--password` flag jaan-bujh
kar hai hi nahi (command line = shell history me leak).

```bash
python3 -m sarix.mail_wizard smtp \
  --host smtp.example.com --user sender@example.com \
  --out ~/.config/sarix/mail.json
# port/security default: 587 + STARTTLS (465 doge to SSL)
# --password-env NAME   (default SARIX_SMTP_PASSWORD)
# --from addr           (user email na ho to zaroori)
# --force               (existing file overwrite)

export SARIX_SMTP_PASSWORD='...'          # asli value sirf env me
export SARIX_MAIL_APPROVAL_SECRET='...'   # approval token ke liye

python3 -m sarix.mail_wizard doctor --config ~/.config/sarix/mail.json
python3 -m sarix.mail_wizard doctor --config ~/.config/sarix/mail.json --probe
```

- Config file atomic write, mode `0600`, bina `--force` overwrite refuse.
- File me literal `password`/`token`/`secret` key milte hi load refuse —
  galti se paste hua secret chup-chaap use nahi hota.
- `security=none` non-localhost par refuse (plaintext password rok).
- **Doctor** kuch bhejta nahi, login nahi karta: config valid hai, password
  env set hai ya nahi (sirf naam + haan/na, value kabhi nahi), port/security
  mismatch warning, file permissions. `--probe` sirf bare TCP connect karta
  hai (no login, no mail); default off, network nahi chhoota.

Code se:

```python
from sarix.mail_wizard import load_config, config_to_env, doctor
from sarix.mail_transport import MailTransport

cfg = load_config("~/.config/sarix/mail.json")
print(doctor(cfg))  # ready hai ya nahi, bina bheje
transport = MailTransport(environ=config_to_env(cfg), approve_fn=human_gate)
result = transport.send(to="friend@example.com", subject="Hi", body="...")
# result["sent"] False, dry_run True — kuch nahi gaya
```

## Gmail API adapter (`sarix/mail_gmail.py`)

```bash
python3 -m sarix.mail_wizard gmail --from sender@example.com \
  --token-file ~/.config/sarix/gmail-token.json \
  --out ~/.config/sarix/mail.json
chmod 600 ~/.config/sarix/gmail-token.json
```

Token do raaste se milta hai (pehla jeet-ta hai):

- `SARIX_GMAIL_ACCESS_TOKEN` env var, ya
- `SARIX_GMAIL_TOKEN_FILE` — JSON `{"access_token": "..."}` ya plain text.
  Group/other-readable file par doctor/status warning deta hai.

Saath me `SARIX_GMAIL_FROM` (sender) zaroori; `SARIX_GMAIL_USER_ID`
default `me`. Send `POST https://gmail.googleapis.com/gmail/v1/users/me/messages/send`
par `{"raw": "<base64url RFC 5322>"}` bhejta hai, `Authorization: Bearer …`
ke saath. `sent=True` sirf tab jab API 2xx **aur** message `id` de; 2xx
bina id = NOT sent mana jata hai (retry se pehle mailbox check karo).

```python
from sarix.mail_gmail import GmailMailTransport

gmail = GmailMailTransport(approve_fn=human_gate)  # config env se
print(gmail.config_status())  # has_token haan/na, token value kabhi nahi
result = gmail.send(to="friend@example.com", subject="Hi", body="...")
# dry-run default: kuch nahi gaya, API call hi nahi hui
```

### Seema (honest limits)

- **OAuth flow adapter nahi chalata.** Ready access token chahiye, scope
  `https://www.googleapis.com/auth/gmail.send`. Access token ~1 ghante me
  expire hota hai; **refresh abhi implemented nahi** — token lena/refresh
  karna setup step hai (Google Cloud console me OAuth client + consent).
- **Asli Gmail/SMTP send abhi test nahi hua.** Saare test fake opener /
  fake SMTP se hain; pehla asli send Sir ki approval + asli config se hoga.
- Attachment cap 10 MB, recipient cap 20, header-injection (CR/LF) reject,
  sender spoofing refuse — Wave 2 wale hi rule dono transport par.
- Approval token wahi code issue + spend kare to gate bekaar hai; token
  sirf human approval ke baad core/UI side se issue karo.

## Dry-run proof

`tests/test_mail_wave3.py::TestDryRunProofFullFlow` pura flow chalata hai —
wizard config file → doctor → approval gate wired → SMTP + Gmail dry-run,
aur approval-deny par `dry_run=False` bhi — phir assert karta hai: fake
SMTP instances **0**, Gmail opener calls **0**. Bheja kuch nahi, proof ke
saath.
