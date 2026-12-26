# Sarix UI (`ui/`)

Teen surface, ek niyam: jo hoga pehle dikhega, risky step par approval
lagega, kill switch hamesha haath me rahega.

| File | Kya hai | Kaun serve karta hai |
|---|---|---|
| `index.html` | Hub — teeno surface, server haalat, chalane ka tareeka | Static server (`http.server --directory ui`) |
| `overlay.html` | Task + replay timeline + approval card + kill switch | `python3 -m sarix.ui_server` → `http://127.0.0.1:8765/` |
| `ghost-cursor.html` | Mock screen par ghost cursor, approval card, apna replay JSON | Static server / file (demo; asli click nahi) |
| `companion.html` | Phone approval, kill switch, voice/text command (token gate) | Companion server (alag port, token) — `docs/ANDROID-COMPANION.md` |

## Structure ka faisla: `ui/` hi, `packages/web-ui/` nahi

- `sarix/ui_server.py` aur `sarix/companion.py` dono `ui/overlay.html` /
  `ui/companion.html` path hardcoded serve karte hain. Move karne se dono
  server tootenge, aur unhe badalna is lane ke scope ke bahar hai.
- Dono server **sirf ek akeli HTML file** bhejte hain — static asset
  (CSS/JS file) ka route hai hi nahi. Isliye har page **self-contained**
  hai: CSS/JS usi file me, zero external CDN. External asset nikaalte hi
  asli server par page bina style/script ke khulega.
- Design tokens (kaala + acid lime, `--bg/--panel/--line/--lime/--red`)
  har page me ek jaise rakhe gaye hain taaki teenon surface ek hi product
  lagein, bina shared file ke.

Jab server ko static route mile, tab shared `assets/` nikaalna sahi hoga —
us din tak single-file hi sahi engineering hai, padding nahi.

## API contract (overlay)

| Route | Kaam |
|---|---|
| `GET /api/health` | `{"ok": true}` — page mode (live/demo) isi se tay hota hai |
| `POST /api/do` | `{"task": "..."}` → `{ok, summary, steps[], seconds}`; steps replay timeline me ek-ek karke dikhte hain |
| `POST /api/stop` | Kill switch trip; jawab ka sach summary me dikhta hai |

Step shape: `{ok, seconds, output, action: {kind, description}}` ya flat
`{kind, description, ...}` — dono chalte hain.

## Approval niyam

`mail_send`, `file_delete`, `pay` — ya step par `needs_approval: true` —
replay in par **ruk kar** approval card dikhata hai (overlay + ghost
cursor dono). Reject = replay wahin khatam, aage kuch nahi. Companion par
approval asli server-side pending card hai; overlay/ghost par ye replay
gating hai — asli execution core policy se hota hai, page se nahi.

Kill switch: button ya `Esc` (overlay). Replay turant rukta hai aur
server ho to `POST /api/stop` jata hai; server na ho to page wahi sach
likhta hai, jhootha "stopped" nahi.

## Demo mode ka sach

Server na mile / file seedhi khule to overlay sample task ka demo replay
chalata hai aur summary me saaf likhta hai ki asli kaam nahi hua.
Ghost cursor hamesha mock screen hai. Companion bina token/server ke
connect nahi hota aur wajah dikhata hai.
