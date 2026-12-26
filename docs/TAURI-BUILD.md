# Sarix Desktop (Tauri 2) — Build Guide

## Sach pehle: BUILD UNTESTED

Ye guide aur IPC wiring jis VM par likhe gaye, wahan **Rust toolchain
hai hi nahi**, aur jaan-boojh kar install bhi nahi kiya gaya.
Asli naap (26 Dec 2026, authoring VM):

| Cheez | Haal |
|---|---|
| `cargo` | **missing** (`which cargo` khaali) |
| `rustc` | **missing** (`which rustc` khaali) |
| RAM | kul 7.8Gi, **available sirf ~983Mi** (`free -h`) |
| Disk | 125G khaali (`df -h ~`) — disk masla nahi, RAM hai |
| `node` / `npm` | v24.22.1 / 10.9.4 maujood |
| `python3` | 3.12.3 maujood |

Rust toolchain ~1GB+ ka hota hai aur pehla Tauri build RAM-bhaari
hai; ~1Gi available RAM par ye VM uske liye sahi jagah nahi thi.
Isliye Wave 3 Lane 7 me **IPC wiring code + exact build script**
bane, build nahi chala. `scripts/build-desktop.sh check` is VM par
chalakar dekha gaya: script `MISSING: cargo / rustc` bolkar exit 1
se rukta hai, aadha build nahi karta — yahi uska sahi vyavhaar hai.

Jo verify hua hai: config JSON valid, IPC mapping ke static test
(`tests/test_tauri_wiring.py`), bridge JS syntax (`node --check`),
build script syntax (`bash -n`) aur uska toolchain-missing raasta.
Jo verify **nahi** hua: Rust compile, Tauri window khulna, ghost
overlay asli screen par, invoke ka asli round-trip. Pehla asli build
neeche wali machine par hoga; wahan jo error aaye wahi sach hoga.

Publish nahi hua hai. Naam har jagah **Sarix**.

## IPC wiring — kya bana hai

```
frontend JS (desktop/frontend/sarix-bridge.js)
  SarixBridge.doTask(task, {dryRun})
    -> invoke("sarix_do")            [Rust: desktop/src-tauri/src/main.rs]
    -> python3 -m sarix.mcp_server   [one-shot, JSON-RPC stdio]
    -> MCP tool "sarix_do"           [sarix/mcp_server.py -> SarixCore.do]
  SarixBridge.policyCheck(kind, params, description)
    -> invoke("sarix_policy_check")  -> MCP tool "sarix_policy_check"
  SarixBridge.stop(reason)
    -> invoke("sarix_stop")          -> kill-switch FILE seedha Rust se
                                        + "sarix:kill" event dono window ko
  SarixBridge.killStatus()           -> invoke("sarix_kill_status")
  SarixBridge.coreHealth()           -> invoke("core_health")  (MCP ping)
  SarixBridge.ghostShow/Hide/Move(x, y, label)
    -> invoke("ghost_show" ...)      -> ghost window + "sarix:ghost" event
  SarixBridge.approvalDecide(bool)   -> invoke("approval_decide")
                                        STUB: hamesha Err (core me
                                        approval channel abhi nahi bana)
```

- Tauri ke andar bridge `window.__TAURI__.core.invoke` use karta hai
  (`tauri.conf.json` me `app.withGlobalTauri: true`, isliye bundler
  nahi chahiye).
- Aam browser me bridge Python `ui_server` par girta hai:
  `doTask -> POST /api/do`, `stop -> POST /api/stop`,
  `coreHealth -> GET /api/health`. Policy/ghost/kill-status ka HTTP
  route nahi hai — browser me ye saaf Error dete hain.
- Core call ka timeout Rust taraf 180s hai; jawab na aaye to process
  kill + Err. Task 4000 characters se lamba ho to Rust hi rok deta hai.
- Kill switch Python ka intezaar nahi karta: file Rust se banti hai,
  wahi path jo Python dekhta hai (`SARIX_KILLSWITCH`, warna
  `SARIX_SANDBOX/.sarix-killswitch`, warna
  `<SARIX_CORE_DIR>/sandbox/.sarix-killswitch`).
- Ghost page sudhri hui copy `desktop/frontend/ghost-cursor.html`
  hai: transparent full-screen overlay, `sarix:ghost`/`sarix:kill`
  event sunti hai, replay (`loadSteps`, `sarix:replay` postMessage)
  pehle jaisa chalta hai, `needs_approval` par card rukta hai.
  `ui/ghost-cursor.html` (browser demo) is lane me chhua nahi gaya;
  build script staging me sudhri copy rakhta hai, `ui/` badla nahi jata.
- Ghost window click-through hai, isliye approval/kill button Tauri
  me click nahi honge — woh main window ka kaam hai jab core me
  approval channel banega.

Env (shell chalate waqt):

| Env | Matlab | Default |
|---|---|---|
| `SARIX_CORE_DIR` | repo root jahan `sarix/` package hai | shell ka cwd |
| `SARIX_PYTHON` | python binary | `python3` (Windows `py`) |
| `SARIX_SANDBOX` | sandbox folder | `<core>/sandbox` |
| `SARIX_KILLSWITCH` | kill-switch file path | `<sandbox>/.sarix-killswitch` |

## Build — Rust wali machine par, exact kadam

1. **Rust stable** lagao: <https://rustup.rs>
   (`cargo --version` aur `rustc --version` dono chalein).
2. **Node LTS** lagao: <https://nodejs.org>
3. **OS prerequisites** (Tauri 2 docs ki list hi antim sach hai,
   OS/version se badalti hai):
   - Linux (Debian/Ubuntu aam taur par):
     `sudo apt install -y libwebkit2gtk-4.1-dev build-essential curl wget file libxdo-dev libssl-dev libayatana-appindicator3-dev librsvg2-dev patchelf`
   - macOS: Xcode Command Line Tools
   - Windows: MSVC Build Tools + WebView2 runtime
4. **Python 3.12+** rakho; repo root me `sarix/` package maujood ho.
5. Script chalao (repo root se):

   ```bash
   scripts/build-desktop.sh check   # pehle halka: sirf cargo check
   scripts/build-desktop.sh build   # cargo check + tauri build --no-bundle
   ```

   Script khud karta hai: toolchain + WebKitGTK jaanch (na ho to
   saaf rukta hai), frontend staging (`ui/` copy +
   `desktop/frontend/` overlay -> `desktop/dist-frontend/`),
   `npm ci`/`npm install`, phir cargo/tauri. Binary aam taur par
   `desktop/src-tauri/target/release/sarix-desktop` banta hai.
6. Chalao:

   ```bash
   SARIX_CORE_DIR="$PWD" desktop/src-tauri/target/release/sarix-desktop
   ```

7. Dev mode chahiye to alag terminal me pehle
   `python3 -m sarix.ui_server 8765`, phir
   `scripts/build-desktop.sh dev`. Dhyaan: dev me ghost page
   ui_server se nahi milti (route nahi hai) — ghost sirf staged/
   production frontend me sahi khulegi, ye seema abhi hai.

## Pehle build par khaas jaanch (untested hisse)

- Capability permission: `capabilities/default.json` me sirf
  `core:default` hai. Apne invoke command aur event listen isse
  chalte hain ya nahi — pehla build hi batayega.
- `window.emit` / `set_ignore_cursor_events` ka vyavhaar har OS par.
- CSP me `ipc:` / `http://ipc.localhost` joda gaya hai (Tauri 2
  invoke ke liye); console me CSP error aaye to yahi pehle dekho.
- `withGlobalTauri` se `window.__TAURI__` mil raha hai ya nahi
  (bridge ka `SarixBridge.mode()` `"tauri"` bolna chahiye).
- Kill-switch path: shell aur Python ek hi file dekh rahe hain ya
  nahi (`sarix_kill_status` ka path core ke path se milao).

## Seema — kya NAHI hai

- **Build untested** (upar). Koi installer nahi banta:
  `bundle.active: false`, icons nahi bane, signing/notarization
  nahi hai. `--bundle` tabhi jab ye sab taiyaar ho.
- `identifier` `org.sarix.desktop` placeholder hai — publish se
  pehle asli domain ke hisaab se badalna hoga (publish alag haan par).
- **Approval wired nahi hai** — `approval_decide` stub Err deta hai.
- Shell screen control nahi karta; click/type Python operator ka
  kaam hai, shell sirf command + ghost dikhata hai.
- CSP me `unsafe-inline` hai (single-file page). Script alag file
  me nikaal kar CSP sakht karna baaki hai.
- Har core call naya Python process hai (one-shot MCP). Lagataar
  chalne wala core process + streaming progress baad ka kaam hai.
