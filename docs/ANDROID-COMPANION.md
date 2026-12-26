# Sarix Android Companion — Play-safe design

Naam spelling: **Sarix** (sirf pehla letter capital).

## Ek line me

Phone Sarix ka **remote** hai, operator nahi. Asli kaam computer par core
karta hai; phone par sirf chaar cheezein hoti hain — **approval card
approve/reject, kill switch, voice-text command, status**. Companion khud
koi action execute nahi karta: faisla record hota hai, execution core
policy dobara check karke karta hai. Ek hi exception hai — "ruk / band
karo" aur kill-switch button kill switch trip karte hain, kyunki rukna
hamesha safe hai.

Aaj ki sachhi haalat: yeh **local web companion** hai (phone browser me
khulta hai, `sarix/companion.py` + `ui/companion.html`). Native Android
app, push notification, aur dusri apps ko chalane wala operator abhi
**nahi** bana hai. Approval card polling se aata hai (har 5 second),
push se nahi. Asli phone par test bhi abhi nahi hua hai — test asli HTTP
request se server thread par hue hain.

## Chalao

```bash
# 1) Token file banao (token print nahi hoga, file me 600 permission par rahega)
python3 -m sarix.companion --init-token-file ~/.sarix/companion-token

# 2) Sirf localhost (computer ke browser ke liye)
python3 -m sarix.companion

# 3) Phone ke liye LAN par (explicit ijazat + warning ke saath)
python3 -m sarix.companion --host 0.0.0.0 --allow-lan
# Phone browser me: http://<computer-ka-LAN-IP>:8766/
# Token wahan type karo. Browser menu se "Add to Home screen" kar sakte ho.
```

Token teen jagah se aa sakta hai, is kram me: env
`SARIX_COMPANION_TOKEN`, `--token-file PATH` / env
`SARIX_COMPANION_TOKEN_FILE`, ya default file `~/.sarix/companion-token`
(agar maujood ho). Token na mile to server **start hi nahi hota**
(fail-closed) — bina token khula server kabhi nahi. Token file dusro ke
liye khuli ho (permission 600 se zyada) to bhi server refuse karta hai.
Token kabhi print, log, audit, ya response me nahi jata; commit to bilkul
nahi (`.gitignore` me secrets pehle se band hain, token file repo ke
bahar `~/.sarix/` me rakho).

Pairing link chahiye to fragment wala link ban sakta hai:
`http://<LAN-IP>:8766/#token=<token>` — fragment server tak nahi jata aur
page use padhkar URL se turant hata deta hai. Phir bhi yeh link screenshot
ya chat history me leak ho sakta hai; token haath se type karna zyada
safe hai. Query wala `?token=` jaan-bujh kar support nahi hai — woh
browser history aur server log me padta hai.

## Security seema (sach, chhupaya nahi)

| Khatra | Raksha | Bachi hui seema |
|---|---|---|
| Bina token koi API use kare | Har `/api/*` route par `Authorization: Bearer` token, constant-time compare, bina/galat token par 401. Sirf static HTML shell bina token khulta hai (usme data/secret nahi) | Token jiske paas hai, wohi malik hai — token baanto mat |
| LAN par traffic padha jaye | Default sirf `127.0.0.1`; LAN ke liye explicit `--allow-lan` + badi warning | LAN mode plain **HTTP** hai: usi Wi-Fi wala token/approval padh sakta hai. Sirf ghar ka bharose wala network. Public Wi-Fi, port-forward, internet par **kabhi nahi**. Behtar: Tailscale/VPN, ya HTTPS reverse proxy ke peeche |
| Token guess / brute force | Random 32-byte token, galat koshish par rate-limit (429), pehli failure + limit audit me | Kamzor haath-se-banaya token mat rakho; `--init-token-file` wala use karo |
| Dusri website se CSRF / DNS rebinding | Custom header token (browser preflight bina nahi jayega), CORS bilkul nahi, loopback bind par Host allowlist, CSP + `frame-ancestors 'none'` | LAN bind par Host allowlist nahi lagti (phone IP/mDNS se aata hai); wahan token + no-CORS hi raksha hai |
| Approval card se XSS | Page har server text `textContent` se lagata hai, `innerHTML` kahin nahi | — |
| Purani approval zinda rehkar execute ho | Default 1 ghante me expire; queue sirf memory me — server restart par pending gayab, core ko dobara maangna hoga; faisla sirf `pending` par, doosri baar 409 | Restart ke baad core ka approval flow dobara chalana padega (yeh jaan-bujh kar hai) |
| Audit log toota / likh na paye | Hash-chain audit (`sarix.audit`); approval create/decide aur kill-switch **reset** fail-closed rukte hain | Kill-switch **trip** audit fail par bhi hota hai (rukna audit ke peeche nahi rukega); jawab me `audit_ok: false` sach batata hai |
| Private baat log me pade | Command ka raw text audit me nahi (sirf intent + lambai); token kabhi nahi; approval description/params audit me nahi | Approval **title** audit me jata hai (jawabdehi ke liye) — title me secret mat likho |
| Mic ki awaaz bahar jaye | UI me saaf warning; type karna hamesha option hai | Browser speech service (Chrome me Google) awaaz server tak bhej sakta hai. Private baat type karo. Asli local STT Wave 2 ki alag lane hai |

Kill switch aur audit ke path core ke convention se milte hain
(`<sandbox>.sarix-killswitch`, `<sandbox>.sarix-audit.log`; env
`SARIX_KILLSWITCH` / `SARIX_AUDIT_LOG` se override), taaki phone se trip
core ko sach me roke aur har faisla usi ek hash-chain me jaye jo core
likhta hai.

## API (sab token ke peeche)

| Route | Kaam |
|---|---|
| `GET /` | Mobile page (shell; data nahi) |
| `GET /api/health`, `GET /api/status` | Zinda hai? Kill switch, pending count, audit verify, LAN warning |
| `GET /api/approvals`, `GET /api/approvals/<id>` | Approval list / ek item (core poll kar sakta hai) |
| `POST /api/approvals` | Naya pending card (`title`, `description`, `action`, `tier`, `ttl_seconds`) |
| `POST /api/approvals/<id>/approve` · `/reject` | Faisla — sirf pending par, warna 409; unknown 404 |
| `POST /api/killswitch/trip` | Turant roko (confirm nahi maangta) |
| `POST /api/killswitch/reset` | `{"confirm": true}` zaroori; audit fail ho to reset nahi |
| `POST /api/command` | `{"text": "report file dhundho"}` → intent result, `executed: false`; "ruk" trip karta hai |

Core integration (in-process): `CompanionServer(on_decision=callback)`
aur `server.add_approval(title, description, action, tier)` — faisla
callback se milega, ya core `GET /api/approvals/<id>` poll kare. Faisla
milne par bhi core ko policy dobara check karni hai; khaaskar T4 (pay)
kabhi auto nahi, approval ke baad bhi asal payment rail ka apna confirm
rahega.

## Companion pehle kyun (native operator se pehle)

1. **Play review ka khatra zero.** Koi APK nahi, koi permission nahi, koi
   declaration nahi. Aaj hi phone par chalta hai.
2. **Sabse khatarnak cheezein phone par hain hi nahi.** Screen padhna,
   dusri app me click/type, background me chalna — kuch nahi. Phone
   chori ho jaye to bhi sirf token hai, operator nahi; token badal do,
   khel khatam.
3. **Approval aur kill switch hi asal zaroorat hain.** Sarix desktop par
   kaam kare, bada faisla phone par aaye, galat lage to jeb se roko —
   yahi roz ka istemal hai. Phone par poora operator uske baad ki baat hai.
4. **Har phone par chalta hai.** Android, iPhone, purana phone — browser
   hi kaafi hai. "Add to Home screen" se app jaisa lagta hai.
5. **Pehle istemal sabit karo, phir native banao.** Approval flow, Hinglish
   command, kill switch — yeh web par sabit ho jaye, tab native companion
   (push notification, biometric approve, QR pairing) banana samajhdari
   hai. Ulta kram mahina kha jayega aur Play policy se ladna padega.

## AccessibilityService operator sideload-only kyun

Phone ki dusri apps ko padhna aur unme click/type karna Android me
**AccessibilityService** se hota hai. Sarix ka operator bilkul wahi hai:
khud plan karke, khud faisla lekar, khud action chalana. Google Play ki
policy is par saaf hai (official page: *Use of the AccessibilityService
API*, Play Console Help —
https://support.google.com/googleplay/android-developer/answer/10964491):

- Accessibility API ka woh istemal jo app ko **khud action shuru, plan aur
  execute** karne de (autonomous agent), Play par **sakhti se mana** hai.
  Automation sirf **sankre, saaf samajh aane wale maksad** ke liye allowed
  hai — "sab kaam karne wala operator" sankra maksad nahi hai.
- `isAccessibilityTool=true` sirf un apps ke liye hai jinka **mukhya
  maksad** divyangjanon ki madad hai. Sarix general assistant hai; yeh
  flag lagana jhootha daava hoga.
- Baaki sab ko Play Console me **declaration**, app ke andar **prominent
  disclosure** (data kya padha jayega, kyun) aur user ka **affirmative
  consent** chahiye; jahan sankri API se kaam ho, wahi use karni hai.
  Ghoshna bina ya chhupakar istemal par app suspension / developer
  account band ho sakta hai.

Isiliye design do hisso me banta hai, aur dono ko ek APK me chhupakar
milana kabhi nahi (woh deceptive behaviour hoga):

| Build | Kahan milega | Kya karega |
|---|---|---|
| **Companion** (Play-safe) | Play Store (native version jab bane) / aaj web | Approval, kill switch, voice-text command apne computer ko, status, notification. Sirf sanctioned API: apni app ke andar ka kaam, share/intent, app link, declared foreground service |
| **Operator** (AccessibilityService) | **Sideload only** — signed APK seedha, ya managed/enterprise device | Dusri apps padhna/click/type. User khud install kare, khud accessibility on kare, risk saaf shabdon me samjhaya jaye. Play Protect warning aayegi, update haath se hoga — yeh seema pehle din se saaf |

Policy badalti rehti hai; Play par bhejne se pehle official page dobara
padhna aur declaration usi samay ki policy se milana zaroori hai. Upar ka
saraansh design ka faisla hai, legal salah nahi.

## Play policy seema — feature kahan khada hai

| Feature | Play build me? | Raasta |
|---|---|---|
| Approval card, status, kill switch (apne server ko) | Haan | Normal network + notification permission (`POST_NOTIFICATIONS`) |
| Voice command apne computer ko | Haan | Mic permission + saaf disclosure; awaaz kahan jati hai batana hoga |
| Push par approval (FCM) | Haan | Native companion me; data-safety form me ghoshna |
| Dusri app kholna / share karna | Haan | Intent / share sheet / app link — sanctioned raasta |
| Overlay (dusri app ke upar UI) | Seemit | `SYSTEM_ALERT_WINDOW` declaration + review; bina zaroorat mat lo |
| Background me lagatar chalna | Seemit | Foreground service ka sahi declared type chahiye |
| AccessibilityService se dusri app chalana (autonomous) | **Nahi** | Sideload operator build only (upar dekho) |
| SMS / call log / background location / saari apps ki list | **Nahi** (core feature sabit kiye bina) | Companion ko inki zaroorat hi nahi — maango hi mat |
| Dusri app install karwana, device admin, VPN se traffic padhna | **Nahi** | Sarix companion ke maksad se bahar hai |
| Payment khud chalana | **Nahi** | Approval ke baad bhi asal payment app/rail ka confirm; T4 kabhi auto nahi |

Siddhant ek hai: **jo permission kaam ke liye zaroori nahi, woh maango
hi mat.** Companion ki taakat uski kam permission me hai.

## Aage ka raasta (kram se)

1. **Aaj:** web companion LAN/VPN par; asli phone test (approval, kill
   switch, mic) — abhi baki hai, report me saaf likha hai.
2. **Native companion (Play-safe):** FCM push approval, biometric se
   approve, QR pairing, HTTPS/Tailscale pehchan, offline status cache.
   AccessibilityService isme **nahi** hoga.
3. **Sideload operator (alag build, alag naam-pahchan):** AccessibilityService,
   prominent disclosure apni marzi se bhi, har action audit me, kill switch
   hamesha ek tap par, payment/secret screen par rukna. Play par kabhi
   nahi bhejna; companion ke andar chhupana kabhi nahi.
4. Har kadam par policy dobara check — khaaskar Play submission se pehle.
