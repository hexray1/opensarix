# Sarix macOS Companion — menu-bar remote

Naam spelling: **Sarix** (sirf pehla letter capital). Brand: OpenSarix.

## ⚠️ UNTESTED — sach pehle

**Yeh code kabhi macOS par build ya run nahi hua hai.** Yeh Linux VM par
likha gaya hai jahan Swift toolchain bhi nahi tha, isiliye compile check
tak nahi ho paya. Code documented AppKit / SwiftPM / Security /
UserNotifications API par likha hai aur server ke asli JSON shape
(`sarix/companion.py`) se milaya gaya hai, lekin pehla asli build kisi
Mac par hoga — wahan jo compile error ya behaviour mile, wahi sach hoga.
Tab tak isse "macOS support" mat samjho; yeh ek taiyaar, reviewable
starting point hai. Unit tests (`Tests/`) bhi abhi tak chale nahi hain.

## Ek line me

Mac ke menu bar me Sarix ka **remote**: status, pending approval
approve/reject, aur kill switch trip/reset — companion server
(`sarix/companion.py`, default `http://127.0.0.1:8766`) se baat karke.
Yeh app khud koi action execute **nahi** karti: faisla server par record
hota hai, execution Sarix core policy dobara check karke karta hai
(web/Android companion wala hi niyam). Ek hi exception: kill switch
trip — rukna hamesha safe hai, isiliye woh bina confirmation ke hota hai.

## Kya-kya hai

- **Status item** (menu bar shield icon): pending approvals ka count
  badge, kill switch tripped par `shield.slash`, server unreachable par
  warning shield. Tooltip me haalat shabdon me.
- **Approval menu**: har pending approval ka submenu — description,
  action kind, source, expiry; **Approve…** pehle poora text dikhakar
  confirmation maangta hai, **Reject** seedha hota hai (safe disha).
- **Kill switch**: Trip turant (confirmation nahi), Reset confirmation
  ke baad `{"confirm": true}` ke saath — server audit fail hone par
  reset fail-closed rokta hai, aur woh error yahan verbatim dikhta hai.
- **Polling** har 5 second; naya pending approval aaye to notification
  (sirf bundled `.app` me — bare `swift run` executable me
  UserNotifications API chhua hi nahi jata, kyunki bundle identifier
  nahi hota).
- **Token macOS Keychain me** (`sarix.companion` service), kabhi
  UserDefaults/file/log me nahi, UI me wapas dikhaya bhi nahi jata.
- Server URL menu se badal sakte ho; plain HTTP remote host par pehle
  saaf warning + confirmation, kyunki token us network par padha ja
  sakta hai.

## Chalao (Mac par)

Pehle companion server chalao (repo root se):

```bash
python3 -m sarix.companion --init-token-file ~/.sarix/companion-token
python3 -m sarix.companion            # sirf localhost, port 8766
```

Phir menu-bar app (macOS 13+, Swift 5.9+ / Xcode Command Line Tools):

```bash
cd macos
swift run                             # ya: swift build -c release
swift test                            # core decoding/config tests
```

Pehli baar menu kholo → **Set Token…** → `~/.sarix/companion-token` ka
token paste karo (Keychain me save hoga). Development ke liye env bhi
chalta hai aur Keychain par jeet-ta hai:

```bash
SARIX_COMPANION_TOKEN=... SARIX_COMPANION_URL=http://127.0.0.1:8766 swift run
```

`.app` bundle chahiye to (notifications ke liye zaroori):

```bash
./scripts/make-app.sh                 # build/SarixCompanion.app
open build/SarixCompanion.app
```

Bundle **ad-hoc signed** hai — notarized nahi, Developer ID nahi.
Dusre Mac par Gatekeeper warning dega. `App/Info.plist` ka bundle
identifier (`org.opensarix.companion`) placeholder hai; baantne se pehle
apne control wale domain se badlo. App `LSUIElement` hai — Dock me nahi
dikhegi, sirf menu bar me.

## Server se baat (API)

| App action | Route |
|---|---|
| Status + pending count | `GET /api/status` |
| Approval list | `GET /api/approvals` |
| Approve / Reject | `POST /api/approvals/<id>/approve` · `/reject` |
| Kill switch trip | `POST /api/killswitch/trip` |
| Kill switch reset | `POST /api/killswitch/reset` (`{"confirm": true}`) |

Har request me `Authorization: Bearer <token>` header jata hai — token
kabhi URL/query me nahi. Server error (401 galat token, 409 pehle se
faisla ho chuka, audit fail-closed) menu/alert me server ke apne shabdon
me dikhta hai, chhupaya nahi jata.

Dusri machine ke server se jodna hai to server ko LAN par explicit
`--allow-lan` se kholna hoga (plain HTTP — sirf bharose wala ghar ka
network, kabhi internet/port-forward nahi; `docs/ANDROID-COMPANION.md`
ki security seema yahan bhi waisi hi hai). Behtar raasta: Tailscale/VPN
ya HTTPS reverse proxy, aur app me wahi URL set karo. Bundled app me
`NSAllowsLocalNetworking` hai, isiliye localhost/LAN HTTP chalega; remote
cleartext ATS rokega — yeh jaan-bujh kar hai.

## Seema (jo yeh app nahi hai)

- **Operator nahi hai**: screen padhna, click/type, Accessibility —
  kuch nahi. Woh `sarix/platform_ops.py` ka alag, khud bhi untested,
  hissa hai (`docs/PLATFORM-OPS.md`).
- **Voice command nahi hai**: Hinglish command web companion me hai;
  menu bar me jaan-bujh kar sirf approval/kill-switch/status rakha hai.
- **Push nahi hai**: 5-second polling hai. Server band ho to icon
  warning dikhayega, purana status sach bolkar nahi chalega.
- **Auto-start nahi hai**: Login Items me khud jodo agar chahiye
  (System Settings → General → Login Items), app chup-chaap nahi jodti.
- Approval execute karna, payment, secret dikhana — kabhi nahi, design
  se.

## File map

```
macos/
  Package.swift                  SwiftPM (macOS 13+, zero dependencies)
  Sources/SarixCompanionCore/    Models, HTTP client, Keychain, config
  Sources/SarixCompanion/        main.swift + AppDelegate (status item, menu)
  Tests/                         Core decoding/config unit tests
  App/Info.plist                 .app bundle template (LSUIElement, ATS)
  scripts/make-app.sh            Release build + ad-hoc signed .app
```

## Pehle Mac test ki checklist

1. `swift build` — compile errors? (sabse pehla sach yahi hoga)
2. `swift test` — decoding tests pass?
3. Server chala kar `swift run`: icon aaya? Token set karne par
   "Connected" dikha?
4. `POST /api/approvals` se test card banao → menu me aaya → approve →
   server par status `approved`?
5. Trip → icon `shield.slash`, core ruka? Reset → confirmation ke baad
   clear?
6. Galat token → 401 saaf dikha? Server band → warning icon?
7. `./scripts/make-app.sh` → `.app` khula, notification aaya?

Jo fail ho, yahi README update karo — untested label tabhi hate jab
upar ki checklist asli Mac par pass ho.
