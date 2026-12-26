# Sarix Desktop Shell — Tauri 2 + IPC wiring (Wave 2 scaffold, Wave 3 Lane 7)

## Sach pehle: BUILD UNTESTED

Ye shell jis VM par likha gaya, wahan **Rust toolchain hai hi nahi**,
aur Wave 3 me bhi install nahi kiya gaya — RAM available sirf
~983Mi thi (kul 7.8Gi, `free -h`, 26 Dec 2026), disk 125G khaali.
Toolchain check ka asli result (is VM par):

| Tool | Haal |
|---|---|
| `cargo` | **missing** (`which cargo` khaali) |
| `rustc` | **missing** (`which rustc` khaali) |
| `node` | v24.22.1 maujood |
| `npm` | 10.9.4 maujood |
| Linux system libs | webkit2gtk-4.1 / rsvg2 bhi not installed (Wave 2 `tauri info`) |

Matlab: **koi `cargo build`, koi `tauri dev`, koi `tauri build` yahan
nahi chala. Build untested hai.** Wave 3 me IPC wiring code, frontend
bridge, sudhri ghost page aur exact build script bane hain; verify
sirf static test se hai (`tests/test_tauri_wiring.py` +
`tests/test_desktop_scaffold.py`), compile se nahi. Pehla asli build
Rust wali machine par hoga — poora guide `../docs/TAURI-BUILD.md`,
script `../scripts/build-desktop.sh` (is VM par chalaya gaya:
`MISSING: cargo/rustc` bolkar exit 1, aadha build nahi).

## Kya bana hai

```
desktop/
  package.json                  @tauri-apps/cli ^2, scripts: dev/build/check
  README.md                     ye file
  frontend/
    sarix-bridge.js             JS bridge: Tauri invoke / browser HTTP fallback
    ghost-cursor.html           sudhri ghost overlay (transparent, event-driven)
  src-tauri/
    tauri.conf.json             Tauri 2 config, do window, withGlobalTauri
    Cargo.toml                  tauri = "2", tauri-build = "2", serde_json = "1"
    build.rs                    tauri_build::build()
    capabilities/default.json   sirf core:default, koi shell/fs permission nahi
    src/main.rs                 IPC commands (neeche map) + ghost click-through
scripts/build-desktop.sh        check/dev/build, staging ke saath (repo root se)
docs/TAURI-BUILD.md             build guide + pehle-build jaanch list
```

Do window:

- **main** — `overlay.html` (task input, replay timeline, kill switch).
  Dev me `devUrl` = `http://127.0.0.1:8765` (Python ui_server),
  production me `frontendDist` = `../../ui`; build script staging
  (`desktop/dist-frontend/`) me `ui/` copy par `frontend/` overlay
  rakhta hai, `ui/` folder badla nahi jata.
- **ghost** — `ghost-cursor.html` (staging me sudhri
  `frontend/ghost-cursor.html`), transparent, always-on-top,
  decorations band, taskbar se gayab, shuru me **hidden**, Rust setup
  me `set_ignore_cursor_events(true)` se click-through.
  `ghost_show` / `ghost_hide` / `ghost_move` command use chalate hain.

## IPC map (frontend -> Rust -> Python core)

| JS (`SarixBridge`) | Rust command | Aage |
|---|---|---|
| `doTask(task, {dryRun})` | `sarix_do` | MCP tool `sarix_do` (`sarix/mcp_server.py`) |
| `policyCheck(kind, params, desc)` | `sarix_policy_check` | MCP tool `sarix_policy_check` |
| `stop(reason)` | `sarix_stop` (+ purana `kill_switch_trip`) | kill-switch file Rust se + `sarix:kill` event |
| `killStatus()` | `sarix_kill_status` | `{tripped, path}` |
| `coreHealth()` | `core_health` | MCP `ping` |
| `ghostShow/Hide/Move(x,y,label)` | `ghost_show` aadi | ghost window + `sarix:ghost` event |
| `approvalDecide(approved)` | `approval_decide` | **stub Err** (core me approval channel nahi) |

Transport: har core call par one-shot `python3 -m sarix.mcp_server`,
ek JSON-RPC line andar, ek bahar, 180s timeout. Env: `SARIX_CORE_DIR`,
`SARIX_PYTHON`, `SARIX_SANDBOX`, `SARIX_KILLSWITCH`.
Browser me bridge `ui_server` par girta hai (`/api/do`, `/api/stop`,
`/api/health`); policy/ghost ka HTTP raasta nahi hai, saaf Error aata hai.

## Build steps (Rust wali machine par)

1. Rust lagao: <https://rustup.rs> se stable toolchain (`cargo --version`
   aur `rustc --version` dono chalein). Node LTS bhi.
2. OS ki Tauri prerequisites lagao (Linux par WebKitGTK 4.1, GTK 3,
   librsvg, patchelf waghera; macOS par Xcode CLT; Windows par MSVC +
   WebView2). Sahi list Tauri 2 docs me hai — OS ke hisaab se badalti hai.
3. Repo root se script chalao:
   ```
   scripts/build-desktop.sh check   # sirf cargo check (halka)
   scripts/build-desktop.sh build   # cargo check + tauri build --no-bundle
   ```
   Script toolchain jaanch, frontend staging aur `npm install`
   (lock ho to `npm ci`) khud karta hai.
4. Dev mode: pehle alag terminal me `python3 -m sarix.ui_server 8765`,
   phir `scripts/build-desktop.sh dev` (ya `cd desktop && npm install
   && npm run dev`). Dev me ghost page server se nahi milti — seema neeche.
5. Production bundle abhi band hai (`bundle.active: false`, icons nahi);
   `scripts/build-desktop.sh build --bundle` tabhi jab bundle taiyaar ho.

## Seema — kya NAHI hai

- **Build untested** (upar). Pehle build par chhote error aa sakte hain —
  khaas taur par capability permission, `withGlobalTauri`, CSP `ipc:`
  aur window `url` ka vyavhaar. Jaanch list `../docs/TAURI-BUILD.md` me hai.
- **Asli screen control nahi hai.** Shell click/type nahi karta. Asli kaam
  Python core + policy engine ka hai; shell command bhejta aur dikhata hai.
- **Approval abhi stub hai** (`approval_decide` Err deta hai) kyunki core
  me approval channel bana hi nahi; UI jhootha "approval mil gaya" nahi
  samjhega. Kill switch ab asli hai (file Rust se trip hoti hai).
- **Dev me ghost page server se nahi milti:** Python ui_server sirf
  overlay serve karta hai, `/ghost-cursor.html` route nahi hai. Staged/
  production frontend me sudhri ghost page aati hai; dev me file seedha
  browser me kholo (demo replay chalta hai, asli click kahin nahi hota).
- **Bundle band hai** (`bundle.active: false`): icons nahi bane, signing /
  notarization nahi hai, installer nahi banta. `identifier`
  `org.sarix.desktop` placeholder hai — publish se pehle asli domain ke
  hisaab se badalna hoga (publish Sir ki alag haan par hi; publish nahi hua).
- **CSP me `unsafe-inline` hai** kyunki overlay/ghost single-file
  inline script/style hain. Shell pakka hone par CSP sakht karna hai.
- Naam spelling har jagah **Sarix** (sirf pehla letter capital).
