#!/bin/sh
# Sarix OCR ke liye tesseract (Hindi+English) — bina sudo, user-space.
#
# Debian/Ubuntu par ye script:
#   1. apt ki list/cache apne temp folder me rakhta hai (system nahi
#      chhoota), package sirf DOWNLOAD karta hai (install nahi),
#   2. .deb ko dpkg-deb -x se ~/.local/opt/sarix-tesseract/ me
#      extract karta hai,
#   3. binary chala kar version + language list se verify karta hai.
# Sarix ka sarix/ocr_live.py wahi prefix khud dhoondh leta hai.
#
# Naapa gaya size (Ubuntu 24.04, 2026-12-26): download 9,336 kB
# (7 package: tesseract-ocr, -eng, -hin, -osd, libtesseract5,
# liblept5, libgif7), extract ke baad ~23 MB.
#
# Dusre OS par script kuch install nahi karta, sirf exact command
# chhapta hai — sudo wala kadam hamesha user ka apna faisla hai.
#
# Env: SARIX_OCR_PREFIX se jagah badlo (default ~/.local/opt/sarix-tesseract).
set -eu

PREFIX="${SARIX_OCR_PREFIX:-$HOME/.local/opt/sarix-tesseract}"
BIN="$PREFIX/usr/bin/tesseract"

verify() {
    lib_dir=$(ls -d "$PREFIX"/usr/lib/*linux-gnu* 2>/dev/null | head -n 1)
    tessdata=$(ls -d "$PREFIX"/usr/share/tesseract-ocr/*/tessdata 2>/dev/null | tail -n 1)
    echo "verify: $BIN"
    LD_LIBRARY_PATH="${lib_dir:-$PREFIX/usr/lib}" \
    TESSDATA_PREFIX="${tessdata:-}" \
    OMP_THREAD_LIMIT=1 \
        "$BIN" --version | head -n 1
    LD_LIBRARY_PATH="${lib_dir:-$PREFIX/usr/lib}" \
    TESSDATA_PREFIX="${tessdata:-}" \
    OMP_THREAD_LIMIT=1 \
        "$BIN" --list-langs
}

if command -v tesseract >/dev/null 2>&1; then
    echo "tesseract pehle se PATH par hai:"
    tesseract --version | head -n 1
    tesseract --list-langs
    echo "hin na dikhe to Hindi pack lagao (neeche wale command dekho)."
    exit 0
fi

if [ -x "$BIN" ]; then
    echo "user-space tesseract pehle se hai: $PREFIX"
    verify
    exit 0
fi

if command -v apt-get >/dev/null 2>&1 && command -v dpkg-deb >/dev/null 2>&1; then
    WORK=$(mktemp -d "${TMPDIR:-/tmp}/sarix-ocr-apt.XXXXXX")
    trap 'rm -rf "$WORK"' EXIT
    trap 'rm -rf "$WORK"; exit 130' INT TERM
    mkdir -p "$WORK/lists/partial" "$WORK/cache/archives/partial" "$PREFIX"
    # Timeout chhota rakha hai: ek band mirror poori script na roke.
    APT="apt-get -o Dir::State::Lists=$WORK/lists -o Dir::Cache=$WORK/cache -o Acquire::Languages=none -o Acquire::Retries=1 -o Acquire::http::Timeout=20 -o Acquire::https::Timeout=20"
    # Sirf zaroori hisse ki list lao (main+universe, ek suite, ek
    # archive) — poori system list bhaari padti hai aur band mirror
    # har suite par timeout khata hai. Pehchan na ho to system list.
    OS_ID=""; OS_CODENAME=""
    if [ -r /etc/os-release ]; then
        OS_ID=$(sed -n 's/^ID=//p' /etc/os-release | tr -d '"')
        OS_CODENAME=$(sed -n 's/^VERSION_CODENAME=//p' /etc/os-release | tr -d '"')
    fi
    case "$OS_ID:$OS_CODENAME" in
        ubuntu:?*)
            echo "deb http://archive.ubuntu.com/ubuntu $OS_CODENAME main universe" \
                > "$WORK/sources.list"
            APT="$APT -o Dir::Etc::sourcelist=$WORK/sources.list -o Dir::Etc::sourceparts=-"
            ;;
        debian:?*)
            echo "deb http://deb.debian.org/debian $OS_CODENAME main" \
                > "$WORK/sources.list"
            APT="$APT -o Dir::Etc::sourcelist=$WORK/sources.list -o Dir::Etc::sourceparts=-"
            ;;
    esac
    echo "apt list user-space me la raha hoon (system nahi chhoo raha)..."
    # Ek mirror band ho to bhi baaki list se kaam chal sakta hai.
    $APT update || echo "warning: apt update adhoora raha, aage badh raha hoon"
    echo "package download-only (install nahi, sudo nahi)..."
    $APT install --download-only --no-install-recommends -y \
        tesseract-ocr tesseract-ocr-hin
    echo "extract: $PREFIX"
    for deb in "$WORK"/cache/archives/*.deb; do
        dpkg-deb -x "$deb" "$PREFIX"
    done
    du -sh "$PREFIX" || true
    verify
    echo "ho gaya. Sarix (sarix/ocr_live.py) ye prefix khud dhoondh lega."
    exit 0
fi

cat <<'EOF'
Is OS par user-space raasta nahi mila. Khud lagao (sudo tumhara faisla):

  Debian/Ubuntu : sudo apt install tesseract-ocr tesseract-ocr-hin
  Fedora        : sudo dnf install tesseract tesseract-langpack-hin
  Arch          : sudo pacman -S tesseract tesseract-data-hin
  macOS         : brew install tesseract tesseract-lang

Lagane ke baad jaanch: tesseract --list-langs  (eng aur hin dikhne chahiye)
EOF
exit 2
