#!/bin/sh
# CLI smoke tests: generates real PPM test images, runs the tool,
# and checks exit codes + output. Usage: run_tests.sh [path-to-sarix-frame]
set -eu
BIN="${1:-./build/sarix-frame}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# Generate two 64x48 frames: B differs from A by a white 10x5 block
# at x 20..29, y 10..14 (50 changed pixels). Stdlib-only Python.
python3 - "$TMP" <<'PY'
import sys
tmp = sys.argv[1]
W, H = 64, 48
def write(name, block):
    px = bytearray(W * H * 3)
    if block:
        for y in range(10, 15):
            for x in range(20, 30):
                i = (y * W + x) * 3
                px[i:i+3] = b"\xff\xff\xff"
    with open(f"{tmp}/{name}", "wb") as f:
        f.write(f"P6\n{W} {H}\n255\n".encode())
        f.write(px)
write("a.ppm", False)
write("b.ppm", True)
PY

echo "== info =="
"$BIN" info "$TMP/a.ppm"
"$BIN" hash "$TMP/a.ppm" --json

echo "== diff identical (expect exit 0) =="
"$BIN" diff "$TMP/a.ppm" "$TMP/a.ppm"

echo "== diff changed (expect exit 1) =="
if "$BIN" diff "$TMP/a.ppm" "$TMP/b.ppm" --json > "$TMP/diff.json"; then
    echo "FAIL: diff of changed frames exited 0"; exit 1
else
    [ "$?" -eq 1 ] || { echo "FAIL: diff exit code != 1"; exit 1; }
fi
cat "$TMP/diff.json"
python3 - "$TMP/diff.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
assert d["identical"] is False, d
assert d["changed_pixels"] == 50, d
assert d["bbox"] == {"x_min": 20, "y_min": 10, "x_max": 29, "y_max": 14}, d
assert d["changed_tiles"] == [[1, 0]], d
assert d["frame_hash_a"] != d["frame_hash_b"], d
print("JSON assertions OK")
PY

echo "== diff with threshold 255 (expect identical, exit 0) =="
"$BIN" diff "$TMP/a.ppm" "$TMP/b.ppm" --threshold 255

echo "== missing file (expect exit 2) =="
if "$BIN" info "$TMP/nope.ppm" 2>/dev/null; then
    echo "FAIL: missing file exited 0"; exit 1
else
    [ "$?" -eq 2 ] || { echo "FAIL: missing-file exit code != 2"; exit 1; }
fi

echo "CLI smoke tests: ALL PASS"
