#!/usr/bin/env bash
# Sarix desktop (Tauri 2) build — Wave 3, Lane 7.
#
# SACH: ye script authoring VM par build ke liye NAHI chali hai —
# wahan cargo/rustc hain hi nahi (26 Dec 2026: dono missing, RAM
# available ~983Mi, isliye Rust install bhi nahi kiya gaya).
# Build untested hai. Ye script Rust+WebKitGTK wali machine par
# chalane ke liye hai; pehla asli result wahin milega.
# Poora guide: docs/TAURI-BUILD.md
#
# Istemaal:
#   scripts/build-desktop.sh check     # sirf cargo check (halka)
#   scripts/build-desktop.sh dev       # tauri dev (ui_server alag chalao)
#   scripts/build-desktop.sh build     # tauri build --no-bundle (default)
#   scripts/build-desktop.sh build --bundle
#                                      # installer bundle (icons/signing
#                                      # taiyaar ho tabhi; abhi band hai)
#
# Env:
#   SARIX_CORE_DIR   repo root jahan sarix/ package hai (default: script
#                    ke upar wala folder). Shell runtime par bhi yahi
#                    env core dhundhne ke kaam aata hai.
#   SARIX_PYTHON     python binary (default python3)
set -euo pipefail

MODE="${1:-build}"
BUNDLE=0
if [ "${2:-}" = "--bundle" ]; then BUNDLE=1; fi
case "$MODE" in
  check|dev|build) ;;
  *) echo "Galat mode: $MODE (check|dev|build)" >&2; exit 2 ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${SARIX_CORE_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)}"
DESKTOP="$ROOT/desktop"
STAGE="$DESKTOP/dist-frontend"
PYTHON_BIN="${SARIX_PYTHON:-python3}"

echo "== Sarix desktop build (mode: $MODE) =="
echo "repo:    $ROOT"
echo "desktop: $DESKTOP"

# --- 1. Toolchain jaanch (na ho to saaf ruk jao, aadha build nahi) ---
missing=0
for tool in cargo rustc node npm "$PYTHON_BIN"; do
  if command -v "$tool" >/dev/null 2>&1; then
    echo "ok:      $tool -> $($tool --version 2>/dev/null | head -n1)"
  else
    echo "MISSING: $tool" >&2
    missing=1
  fi
done
if [ "$missing" -ne 0 ]; then
  cat >&2 <<'EOF'

Toolchain adhoora hai — build yahin rukta hai (ye sach hai, error chhupaya nahi).
  Rust:   https://rustup.rs se stable toolchain lagao
          (cargo --version aur rustc --version dono chalein)
  Node:   https://nodejs.org (LTS)
  Python: 3.12+ (core ke liye)
OS prerequisites docs/TAURI-BUILD.md me hain.
EOF
  exit 1
fi

# --- 2. Linux system libs (WebKitGTK) jaanch ---
if [ "$(uname -s)" = "Linux" ]; then
  if command -v pkg-config >/dev/null 2>&1 \
     && pkg-config --exists webkit2gtk-4.1 gtk+-3.0; then
    echo "ok:      webkit2gtk-4.1 + gtk+-3.0 (pkg-config)"
  else
    cat >&2 <<'EOF'
MISSING: Linux Tauri system libs (webkit2gtk-4.1 / gtk+-3.0 pkg-config se nahi mile).
Debian/Ubuntu par aam taur par:
  sudo apt update
  sudo apt install -y libwebkit2gtk-4.1-dev build-essential curl wget file \
    libxdo-dev libssl-dev libayatana-appindicator3-dev librsvg2-dev patchelf
(Exact list Tauri 2 docs me OS/version ke hisaab se hai — wahi antim sach hai.)
EOF
    exit 1
  fi
fi

# --- 3. Frontend staging: ui/ + desktop/frontend overlay ---
# ui/ folder badla NAHI jata. Staging copy me sudhri ghost page aur
# bridge upar rakhe jate hain, phir tauri ko --config se wahi
# frontendDist diya jata hai.
echo "== frontend staging: $STAGE =="
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$ROOT/ui/." "$STAGE/"
cp "$DESKTOP/frontend/ghost-cursor.html" "$STAGE/ghost-cursor.html"
cp "$DESKTOP/frontend/sarix-bridge.js" "$STAGE/sarix-bridge.js"
ls -la "$STAGE"

# --- 4. JS deps (Tauri CLI) ---
cd "$DESKTOP"
if [ -f package-lock.json ]; then
  npm ci
else
  npm install
fi

export SARIX_CORE_DIR="$ROOT"
CONFIG_OVERRIDE='{"build":{"frontendDist":"../dist-frontend"}}'

# --- 5. Mode ke hisaab se asli kadam ---
case "$MODE" in
  check)
    echo "== cargo check (halka, bundle nahi) =="
    cargo check --manifest-path "$DESKTOP/src-tauri/Cargo.toml"
    echo "cargo check PASS — iska matlab compile hua, app chala nahi."
    ;;
  dev)
    echo "== tauri dev =="
    echo "Yaad rakho: alag terminal me Python ui_server chalao:"
    echo "  cd $ROOT && $PYTHON_BIN -m sarix.ui_server 8765"
    echo "(devUrl http://127.0.0.1:8765 wahi serve karta hai;"
    echo " ghost page dev me server se nahi milti — README seema dekho.)"
    npx tauri dev --config "$CONFIG_OVERRIDE"
    ;;
  build)
    echo "== cargo check pehle (fail ho to build par waqt barbaad nahi) =="
    cargo check --manifest-path "$DESKTOP/src-tauri/Cargo.toml"
    if [ "$BUNDLE" -eq 1 ]; then
      echo "== tauri build (bundle ke saath) =="
      echo "CHEETAVNI: bundle.active abhi false hai aur icons nahi bane —"
      echo "installer banne ki ummeed mat rakho jab tak docs/TAURI-BUILD.md"
      echo "ke bundle kadam pure na hon."
      npx tauri build --config "$CONFIG_OVERRIDE"
    else
      echo "== tauri build --no-bundle =="
      npx tauri build --no-bundle --config "$CONFIG_OVERRIDE"
    fi
    echo "Binary aam taur par yahan banta hai:"
    echo "  $DESKTOP/src-tauri/target/release/sarix-desktop"
    echo "Chalane se pehle: SARIX_CORE_DIR=$ROOT set rakho taaki shell"
    echo "Python core (sarix/mcp_server.py) dhundh sake."
    ;;
esac

echo "== ho gaya (mode: $MODE) — jo upar PASS likha hai wahi sach hai =="
