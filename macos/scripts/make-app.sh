#!/bin/bash
# Build SarixCompanion.app from the SwiftPM executable.
#
# The result is ad-hoc signed only: it runs on this Mac, but it is NOT
# notarized and NOT Developer-ID signed, so Gatekeeper will warn on any
# other Mac (right-click > Open, or sign/notarize properly first).
# UNTESTED: this script has never run on a Mac — see ../README.md.
set -euo pipefail

cd "$(dirname "$0")/.."

swift build -c release
BIN_PATH="$(swift build -c release --show-bin-path)/SarixCompanion"

APP_DIR="build/SarixCompanion.app"
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR/Contents/MacOS"
cp "$BIN_PATH" "$APP_DIR/Contents/MacOS/SarixCompanion"
cp "App/Info.plist" "$APP_DIR/Contents/Info.plist"

codesign --force --sign - "$APP_DIR"

echo "Built: $APP_DIR"
echo "Run:   open $APP_DIR"
