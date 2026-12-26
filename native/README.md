# OpenSarix native — frame analysis core (C++)

Asli kaam wala C++ helper: screen **frame analysis**. PPM frame padhkar
frame hash aur changed-region detection karta hai — ye woh core hai jo
screen-operator loop me "screen badli kya, kahan badli" decide karta hai,
taaki pura frame dobara process/OCR karne ki jagah sirf badla hua hissa
dekha jaye.

## Sach label (scope)

- **Ye hai:** frame analysis core — PPM (P6 binary / P3 ASCII, 8-bit)
  parsing, exact frame hash (FNV-1a 64), perceptual dHash (64-bit),
  changed-region detection (changed pixels/%, bounding box, mean/max
  channel diff, changed-tile grid), CLI + reusable C++ library.
- **Ye nahi hai:** screen capture. Asli capture OS-specific hai
  (X11 / Wayland / Win32 / macOS) aur abhi baaki hai — woh layer frame
  capture karke PPM (ya isi library ko in-memory `Frame`) degi, analysis
  ye core karega. PNG/JPEG decoding bhi isme nahi hai; capture layer
  convert karega.

## Build

```sh
make            # -> build/sarix-frame   (g++, C++17, zero dependencies)
make test       # unit tests + CLI smoke tests (test images generate hote hain)
make clean
```

CMake bhi hai:

```sh
cmake -S . -B build-cmake && cmake --build build-cmake
ctest --test-dir build-cmake --output-on-failure
```

## Use

```sh
build/sarix-frame info frame.ppm
build/sarix-frame hash frame.ppm --json
build/sarix-frame diff before.ppm after.ppm
build/sarix-frame diff before.ppm after.ppm --threshold 8 --tile 32 --json
```

Example `diff` output (64x48 frame, 10x5 white block added):

```
changed_pixels: 50/3072 (1.6276%)
bbox:           x 20..29, y 10..14 (10x5)
changed_tiles:  1 of 4x3 grid (tile 16px) (1,0)
result:         CHANGED
```

Exit codes scripting ke liye: `0` = ok / diff me identical,
`1` = diff me change mila, `2` = error.

- `--threshold N`: pixel tabhi changed jab kisi channel ka farq `> N`
  ho (noise ignore karne ke liye).
- `--tile N`: changed-tile grid ka tile size (default 16px) — partial
  re-OCR / re-render ke liye kaun se hisse badle, ye batata hai.
- `frame_hash`: exact-content hash — ek pixel badla to hash badla.
- `dhash` + `dhash_distance`: perceptual — near-duplicate frame pe
  distance chhota rehta hai.

## Layout

```
include/sarix/frame.hpp   public API (Frame, load_ppm, frame_hash,
                          dhash, diff_frames)
src/frame.cpp             implementation
src/main.cpp              sarix-frame CLI
tests/test_frame.cpp      unit tests (parser, hash, diff, threshold)
tests/run_tests.sh        CLI smoke tests, PPM test images generate karke
Makefile / CMakeLists.txt dono build routes
```

Library dusre native code me seedha link ho sakti hai
(`sarix_frame` CMake target / `src/frame.cpp` + `include/`).
