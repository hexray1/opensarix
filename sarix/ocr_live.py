"""Sarix OCR live lane (Wave 3, Lane 8): asli tesseract, Hindi+English.

Wave 2 ka ``sarix.ocr`` preprocessing (Netpbm parse, grayscale, Otsu,
binarize) aur PATH par tesseract dhoondhna deta hai. Ye module uske
upar teen cheezein jodta hai:

1. **User-space tesseract discovery** — sudo ke bina
   ``scripts/install-ocr.sh`` tesseract ko
   ``~/.local/opt/sarix-tesseract/`` me extract karta hai (apt
   download-only + ``dpkg-deb -x``). ``find_tesseract`` pehle
   ``SARIX_TESSERACT`` env, phir PATH, phir wahi user-space prefix
   dekhta hai, aur subprocess ke liye ``LD_LIBRARY_PATH`` +
   ``TESSDATA_PREFIX`` khud set karta hai.
2. **Behtar preprocessing, number ke saath** — percentile contrast
   stretch (outlier-safe), noise ho tabhi 3x3 median, Otsu binarize,
   isolated speckle saaf, upscale, safed border (quiet zone). Har
   stage ke pixel stats (mean/stdev/min/max/black-ratio) report me
   aate hain — pehle/baad ka farak andhere me nahi rehta.
3. **Stdlib test image** — 5x7 bitmap font se English text aur ek
   Devanagari sample strip (``नमस्ते भारत``) khud draw hota hai, taaki
   preprocessing + Hindi/English OCR asli image par test ho, bina
   kisi bahari package ke. Devanagari strip ek bitmap fixture hai
   (Noto Sans Devanagari Bold se capture, OFL font); runtime par
   sirf stdlib chalta hai.

Sach / seema:
- Tesseract na mile to ``ok=False``, khaali text, install raasta —
  jhootha OCR text kabhi nahi.
- Maangi gayi language (jaise ``hin``) installed na ho to OCR chalaya
  hi nahi jata; error me kaunsi language ghayab hai saaf likhta hai.
- Preprocessing sirf Netpbm (PGM/PPM/PBM) par hai (stdlib PNG/JPEG
  decode nahi karta); PNG/JPEG seedha tesseract ko jata hai.
- ``OMP_THREAD_LIMIT=1`` default set hota hai: chhoti/shared CPU par
  tesseract ke OpenMP thread thrash karke OCR ko ~100x dheema kar
  dete hain (is VM par naapa gaya: bina limit ~15-20s, limit ke
  saath ~0.1s). Caller ne pehle se set kiya ho to wahi rehta hai.
- Ye module kabhi kuch install nahi karta, sudo kabhi nahi chalata.
"""

from __future__ import annotations

import base64
import glob
import math
import os
import random
import shutil
import subprocess

from sarix.ocr import (
    INSTALL_HINT,
    RasterImage,
    binarize,
    encode_pgm,
    otsu_threshold,
    parse_netpbm,
    to_grayscale,
)

__all__ = [
    "USER_PREFIX",
    "find_tesseract",
    "pixel_stats",
    "percentile",
    "stretch_contrast_percentile",
    "median_filter",
    "remove_speckle",
    "count_isolated",
    "upscale",
    "add_border",
    "preprocess_live",
    "render_text_image",
    "render_hindi_sample",
    "render_sample_image",
    "run_ocr_bytes",
    "run_ocr_file",
]

USER_PREFIX = os.path.join("~", ".local", "opt", "sarix-tesseract")
_OCR_TIMEOUT_SECONDS = 60


# ----------------------------------------------------------------------
# Tesseract discovery (PATH + user-space prefix, bina sudo)
# ----------------------------------------------------------------------

def _prefix_candidate(home: str) -> dict | None:
    """``~/.local/opt/sarix-tesseract`` wala user-space install dhoondho."""
    root = os.path.join(home, ".local", "opt", "sarix-tesseract")
    binary = os.path.join(root, "usr", "bin", "tesseract")
    if not (os.path.isfile(binary) and os.access(binary, os.X_OK)):
        return None
    tessdata = None
    for pattern in (
        os.path.join(root, "usr", "share", "tesseract-ocr", "*", "tessdata"),
        os.path.join(root, "usr", "share", "tessdata"),
    ):
        hits = sorted(glob.glob(pattern))
        if hits:
            tessdata = hits[-1]
            break
    # Arch wala lib dir pehle (usr/lib/x86_64-linux-gnu), warna usr/lib.
    lib_dirs = sorted(
        glob.glob(os.path.join(root, "usr", "lib", "*linux-gnu*"))
    ) or [os.path.join(root, "usr", "lib")]
    return {
        "path": binary,
        "source": "user-prefix",
        "tessdata_prefix": tessdata,
        "ld_library_path": lib_dirs[0] if lib_dirs else None,
    }


def find_tesseract(env=None, home=None) -> dict:
    """Asli tesseract dhoondho: env override -> PATH -> user prefix.

    ``SARIX_TESSERACT=""`` matlab jaan-boojh kar band (test).
    ``SARIX_TESSERACT=/path`` matlab sirf wahi binary, fallback nahi.
    Mila to version + language list asli binary se poochh kar aati hai.
    """
    env = os.environ if env is None else env
    home = os.path.expanduser("~") if home is None else home
    result = {
        "available": False,
        "path": None,
        "source": None,
        "version": None,
        "languages": [],
        "tessdata_prefix": None,
        "ld_library_path": None,
        "install_hint": INSTALL_HINT,
    }
    override = env.get("SARIX_TESSERACT")
    candidate = None
    if override is not None:
        if override == "":
            result["install_hint"] = (
                "SARIX_TESSERACT='' se OCR jaan-boojh kar band hai")
            return result
        candidate = {"path": override, "source": "env",
                     "tessdata_prefix": env.get("TESSDATA_PREFIX"),
                     "ld_library_path": None}
    else:
        on_path = shutil.which("tesseract", path=env.get("PATH"))
        if on_path:
            candidate = {"path": on_path, "source": "path",
                         "tessdata_prefix": env.get("TESSDATA_PREFIX"),
                         "ld_library_path": None}
        else:
            candidate = _prefix_candidate(home)
    if candidate is None:
        return result
    result.update(candidate)
    run_env = _subprocess_env(env, result)
    try:
        proc = subprocess.run([candidate["path"], "--version"],
                              capture_output=True, text=True, timeout=15,
                              env=run_env)
        first = (proc.stdout or "").strip().splitlines()
        # Shared-library error stderr par aata hai aur exit != 0 hota
        # hai — use version samajhna jhooth hoga, isliye sakht jaanch.
        if proc.returncode != 0 or not first \
                or not first[0].startswith("tesseract"):
            detail = (proc.stderr or proc.stdout or "").strip()
            result["install_hint"] = (
                "tesseract mila par chala nahi"
                + (f": {detail.splitlines()[0]}" if detail else ""))
            return result
        result["version"] = first[0]
        proc = subprocess.run([candidate["path"], "--list-langs"],
                              capture_output=True, text=True, timeout=15,
                              env=run_env)
        result["languages"] = [
            ln.strip() for ln in (proc.stdout or "").splitlines()
            if ln.strip() and not ln.startswith("List of")
        ]
    except (OSError, subprocess.TimeoutExpired) as exc:
        result["install_hint"] = f"tesseract mila par chala nahi: {exc}"
        return result
    if result["version"] is None:
        result["install_hint"] = "tesseract mila par --version khaali aaya"
        return result
    result["available"] = True
    result["install_hint"] = None
    return result


def _subprocess_env(env, found: dict) -> dict:
    """Tesseract subprocess ka env: user-prefix libs + thread limit."""
    run_env = dict(env)
    if found.get("ld_library_path"):
        old = run_env.get("LD_LIBRARY_PATH")
        run_env["LD_LIBRARY_PATH"] = (
            found["ld_library_path"] + (os.pathsep + old if old else ""))
    if found.get("tessdata_prefix"):
        run_env["TESSDATA_PREFIX"] = found["tessdata_prefix"]
    # Shared/chhoti CPU par OpenMP thrash rokna (module docstring dekho).
    run_env.setdefault("OMP_THREAD_LIMIT", "1")
    return run_env


# ----------------------------------------------------------------------
# Pixel stats + preprocessing stages (sab number ke saath)
# ----------------------------------------------------------------------

def _require_gray(image: RasterImage, fn: str) -> None:
    if image.channels != 1:
        raise ValueError(f"{fn} ke liye grayscale chahiye, pehle to_grayscale()")


def pixel_stats(image: RasterImage) -> dict:
    """Gray image ke asli number: mean/stdev/min/max/median/black-ratio."""
    _require_gray(image, "pixel_stats")
    px = image.pixels
    n = len(px)
    if n == 0:
        raise ValueError("khaali image ke stats nahi hote")
    mean = sum(px) / n
    variance = sum((v - mean) ** 2 for v in px) / n
    hist = [0] * 256
    for v in px:
        hist[v] += 1
    return {
        "width": image.width,
        "height": image.height,
        "pixels": n,
        "min": min(px),
        "max": max(px),
        "mean": round(mean, 2),
        "stdev": round(math.sqrt(variance), 2),
        "median": percentile(image, 50),
        "p5": percentile(image, 5),
        "p95": percentile(image, 95),
        "unique_values": sum(1 for c in hist if c),
        "black_ratio": round(sum(hist[:128]) / n, 4),
    }


def percentile(image: RasterImage, pct: float) -> int:
    """Gray pixel ka percentile value (nearest-rank, 0-100)."""
    _require_gray(image, "percentile")
    if not 0 <= pct <= 100:
        raise ValueError("percentile 0-100 ke beech hona chahiye")
    hist = [0] * 256
    for v in image.pixels:
        hist[v] += 1
    rank = max(1, math.ceil(pct / 100 * len(image.pixels)))
    seen = 0
    for level, count in enumerate(hist):
        seen += count
        if seen >= rank:
            return level
    return 255


def stretch_contrast_percentile(image: RasterImage, low_pct=1.0,
                                high_pct=99.0) -> RasterImage:
    """Percentile contrast stretch: outlier pixel poora range nahi khaate.

    Wave 2 ka min-max stretch ek safed/kaale noise pixel se bekaar ho
    jata hai; yahan low/high percentile ko 0/255 par map kiya jata hai
    aur uske bahar wale clip hote hain. Range khaali ho to image
    jaisi hai waisi (guess nahi).
    """
    _require_gray(image, "stretch_contrast_percentile")
    lo = percentile(image, low_pct)
    hi = percentile(image, high_pct)
    if hi <= lo:
        return RasterImage(image.width, image.height, 1, image.pixels)
    span = hi - lo
    lut = bytes(
        0 if v <= lo else 255 if v >= hi
        else ((v - lo) * 255 + span // 2) // span
        for v in range(256)
    )
    return RasterImage(image.width, image.height, 1,
                       image.pixels.translate(lut))


def median_filter(image: RasterImage) -> RasterImage:
    """3x3 median — salt-and-pepper noise saaf, kinare zyada bache rehte hain.

    Kinare wale pixel par window image ke andar hi rehti hai (clamp).
    """
    _require_gray(image, "median_filter")
    w, h, px = image.width, image.height, image.pixels
    out = bytearray(len(px))
    for y in range(h):
        y0, y1 = max(0, y - 1), min(h - 1, y + 1)
        for x in range(w):
            x0, x1 = max(0, x - 1), min(w - 1, x + 1)
            window = sorted(
                px[yy * w + xx]
                for yy in range(y0, y1 + 1)
                for xx in range(x0, x1 + 1)
            )
            out[y * w + x] = window[len(window) // 2]
    return RasterImage(w, h, 1, bytes(out))


def count_isolated(image: RasterImage) -> int:
    """Akele khade kaale pixel ginno (8 padosi me ek bhi kaala nahi).

    Ye salt-noise ka andaza hai: asli text stroke me har kaale pixel
    ke padosi kaale hote hain, noise pixel akela hota hai.
    """
    _require_gray(image, "count_isolated")
    w, h, px = image.width, image.height, image.pixels
    isolated = 0
    for y in range(h):
        for x in range(w):
            if px[y * w + x] >= 128:
                continue
            neighbours = [
                px[yy * w + xx]
                for yy in range(max(0, y - 1), min(h, y + 2))
                for xx in range(max(0, x - 1), min(w, x + 2))
                if (xx, yy) != (x, y)
            ]
            if neighbours and all(v >= 128 for v in neighbours):
                isolated += 1
    return isolated


def remove_speckle(image: RasterImage) -> tuple[RasterImage, int]:
    """Binary image se akele kaale pixel hatao; kitne hate, wo bhi batao."""
    _require_gray(image, "remove_speckle")
    w, h = image.width, image.height
    px = bytearray(image.pixels)
    removed = 0
    for y in range(h):
        for x in range(w):
            if px[y * w + x] >= 128:
                continue
            neighbours = [
                image.pixels[yy * w + xx]
                for yy in range(max(0, y - 1), min(h, y + 2))
                for xx in range(max(0, x - 1), min(w, x + 2))
                if (xx, yy) != (x, y)
            ]
            if neighbours and all(v >= 128 for v in neighbours):
                px[y * w + x] = 255
                removed += 1
    return RasterImage(w, h, 1, bytes(px)), removed


def upscale(image: RasterImage, factor: int = 2,
            method: str = "auto") -> RasterImage:
    """Integer upscale. Binary image par nearest, gray par bilinear.

    Tesseract bahut chhote text par kamzor padta hai, lekin bade
    text ko aur bada karna ulta bigadta hai (naap ``docs/OCR.md``
    me hai) — isliye ``preprocess_live`` ka auto-scale sambhal kar
    chalta hai, ye function sirf maanga gaya factor lagata hai.
    """
    _require_gray(image, "upscale")
    if factor < 1:
        raise ValueError("upscale factor 1 ya usse bada hona chahiye")
    if factor == 1:
        return RasterImage(image.width, image.height, 1, image.pixels)
    if method == "auto":
        method = "nearest" if set(image.pixels) <= {0, 255} else "bilinear"
    if method not in ("nearest", "bilinear"):
        raise ValueError(f"anjaan upscale method: {method}")
    w, h, px = image.width, image.height, image.pixels
    ow, oh = w * factor, h * factor
    out = bytearray(ow * oh)
    for oy in range(oh):
        for ox in range(ow):
            if method == "nearest":
                out[oy * ow + ox] = px[(oy // factor) * w + ox // factor]
            else:
                # Centre-aligned bilinear sampling.
                sx = (ox + 0.5) / factor - 0.5
                sy = (oy + 0.5) / factor - 0.5
                x0 = max(0, min(w - 1, math.floor(sx)))
                y0 = max(0, min(h - 1, math.floor(sy)))
                x1 = min(w - 1, x0 + 1)
                y1 = min(h - 1, y0 + 1)
                fx = max(0.0, min(1.0, sx - x0))
                fy = max(0.0, min(1.0, sy - y0))
                top = px[y0 * w + x0] * (1 - fx) + px[y0 * w + x1] * fx
                bottom = px[y1 * w + x0] * (1 - fx) + px[y1 * w + x1] * fx
                out[oy * ow + ox] = round(top * (1 - fy) + bottom * fy)
    return RasterImage(ow, oh, 1, bytes(out))


def add_border(image: RasterImage, border: int = 12,
               value: int = 255) -> RasterImage:
    """Chaaron taraf safed quiet zone — tesseract kinare ka text nahi kaatta."""
    _require_gray(image, "add_border")
    if border < 0:
        raise ValueError("border negative nahi ho sakta")
    if border == 0:
        return RasterImage(image.width, image.height, 1, image.pixels)
    ow = image.width + 2 * border
    oh = image.height + 2 * border
    out = bytearray([value]) * (ow * oh)
    for y in range(image.height):
        start = (y + border) * ow + border
        out[start:start + image.width] = \
            image.pixels[y * image.width:(y + 1) * image.width]
    return RasterImage(ow, oh, 1, bytes(out))


def preprocess_live(data: bytes, scale="auto", border: int = 12,
                    denoise: bool = True) -> tuple[bytes, dict]:
    """Netpbm bytes -> OCR-ready PGM + har stage ke number.

    Pipeline: parse -> grayscale -> percentile contrast -> (noise ho
    to) median -> Otsu binarize -> speckle saaf -> upscale -> border.
    Median tabhi chalta hai jab akele noise pixel sach me dikhe
    (ratio > 0.05%), warna patle stroke bigadne ka khatra rehta hai —
    report me ``median_applied`` saaf likha aata hai.

    ``scale="auto"`` (default) naap par rakha hai: is lane ke test
    image par 2x/3x upscale ne English OCR bigada (``HELLO SARIX``
    -> ``HELLU SHRI``) aur sirf bahut chhoti image (height <= 40)
    par fayda diya, isliye auto sirf wahi 2x karta hai, warna 1x.
    Caller chahe to ``scale=2`` jaise number dekar zabardasti
    upscale kar sakta hai; report me ``scale_used`` aata hai.
    """
    if scale != "auto" and (not isinstance(scale, int) or scale < 1):
        raise ValueError("scale 'auto' ya 1+ integer hona chahiye")
    image = parse_netpbm(data)
    gray = to_grayscale(image)
    stages = [{"stage": "grayscale", **pixel_stats(gray)}]

    stretched = stretch_contrast_percentile(gray)
    stages.append({"stage": "contrast_percentile",
                   **pixel_stats(stretched)})

    isolated = count_isolated(stretched)
    isolated_ratio = isolated / len(stretched.pixels)
    median_applied = bool(denoise and isolated_ratio > 0.0005)
    cleaned = median_filter(stretched) if median_applied else stretched
    if median_applied:
        changed = sum(1 for a, b in zip(stretched.pixels, cleaned.pixels)
                      if a != b)
        stages.append({"stage": "median_denoise",
                       "changed_pixels": changed,
                       **pixel_stats(cleaned)})

    threshold = otsu_threshold(cleaned)
    binary = binarize(cleaned)
    binary, speckles = remove_speckle(binary)
    stages.append({"stage": "otsu_binarize", "otsu_threshold": threshold,
                   "speckles_removed": speckles, **pixel_stats(binary)})

    scale_used = (2 if binary.height <= 40 else 1) \
        if scale == "auto" else scale
    scaled = upscale(binary, factor=scale_used)
    stages.append({"stage": f"upscale_{scale_used}x",
                   **pixel_stats(scaled)})

    final = add_border(scaled, border=border)
    stages.append({"stage": "border", **pixel_stats(final)})

    report = {
        "width_in": image.width,
        "height_in": image.height,
        "channels_in": image.channels,
        "width_out": final.width,
        "height_out": final.height,
        "otsu_threshold": threshold,
        "isolated_pixels": isolated,
        "isolated_ratio": round(isolated_ratio, 6),
        "median_applied": median_applied,
        "scale_used": scale_used,
        "speckles_removed": speckles,
        "black_ratio_before": stages[0]["black_ratio"],
        "black_ratio_after": stages[-1]["black_ratio"],
        "stages": stages,
    }
    return encode_pgm(final), report


# ----------------------------------------------------------------------
# Stdlib test image: 5x7 bitmap font (English) + Devanagari strip
# ----------------------------------------------------------------------

_FONT_5X7 = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11100", "10010", "10001", "10001", "10001", "10010", "11100"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "10101", "01010"),
    "X": ("10001", "01010", "00100", "00100", "00100", "01010", "10001"),
    "Y": ("10001", "01010", "00100", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11111", "00010", "00100", "00010", "00001", "10001", "01110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    " ": ("00000",) * 7,
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    ",": ("00000", "00000", "00000", "00000", "01100", "00100", "01000"),
    ":": ("00000", "01100", "01100", "00000", "01100", "01100", "00000"),
    "-": ("00000", "00000", "00000", "01110", "00000", "00000", "00000"),
    "!": ("00100", "00100", "00100", "00100", "00100", "00000", "00100"),
    "?": ("01110", "10001", "00001", "00110", "00100", "00000", "00100"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "'": ("00100", "00100", "01000", "00000", "00000", "00000", "00000"),
    "+": ("00000", "00100", "00100", "01110", "00100", "00100", "00000"),
}

# "नमस्ते भारत" — 265x52 packed bitmap (1 = syahi), Noto Sans
# Devanagari Bold (OFL) se ek baar capture kiya gaya fixture.
# Runtime par koi font/package nahi chahiye, sirf ye bytes khulte hain.
_HINDI_W, _HINDI_H = 265, 52
_HINDI_BITS_B64 = (
    "AAAAAAAAAAAAAAAAAAeAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/"
    "+AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAP/wAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAD/+AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAA//wAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAH/+AAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAB//gAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAP8AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAB/A"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAP4AAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAD+AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAfwAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAH8AAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/AAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAP4AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAD+AAA"
    "AP8AAAAAAAAAAAAAAAAAAP/////////////////////gAAP/wB//////////////"
    "/4D/////////////////////4AAH//Af//////////////+A////////////////"
    "/////+AAD//4H///////////////gP/////////////////////gAA//+B//////"
    "/////////4D/////////////////////4AAfx/wf//////////////+A////////"
    "/////////////+AAH4P8H///////////////gAAAA/wAf4Af4AA/wAAAA/wAAB+B"
    "/gD/AP8AAH+AAAAP8AAAAAH8AH+AH+AAH8AAAAP4AAAPwf4A/wD/AAA/gAAAD+AA"
    "AAAB/AB/gB/gAB/AAAAD+AAAD+H+AP8A/wAAP4AAAA/gAAAAAfwAf4Af4AAfwAAA"
    "A/gAAA/9/gD/AP8AAD+AAAAP4AAAAAH8AH+AH+AAH8AAAAP4AAAH+f4A/wD/AAA/"
    "gAAAD+AAAAAB/AB/gB/gAD/AAAAD+AAAA/n+AP8A/wAAf4AAAA/gAAAAAfwAf4Af"
    "4AQ/wAAP//gAAAD5/gD/AP8AAH+AAD//4AAH///8AH+AH+A/v8AB///4AAAAGf4A"
    "/wD/Afz/gAf//+AAH////AB/gB/gf//AB///+AAAAAH+AP8A/wP//4Af///gAD//"
    "//wAf4Af4H//gB////gAAAAB/gD/AP8D//8AP///4AA////8Af///+B////////4"
    "AAAAA////wD/A//+AH///+AAP////AP////gf///////+AAAAA////8A/wP//gD/"
    "///gAD////wH////4H////////gAAAAf////AP8D//gA////4AA////8B////+B/"
    "////4AP4AAAAH////wD/A//wAf+AD+AAH/wB/Af////gP////4AD+AAAAB////8A"
    "/wH/wAH+AA/gAA/8AfwH////4B/h//+AA/gAAAAf////AP8A/4AB/gAP4AAP/AH8"
    "A////+Af8A//gAP4AAAAD////wD/AP/AAf4AD+AAA/gB/AP/gB/gD/gAf4AD+AAA"
    "AA/+AP8A/wB/4AH+AA/gAAH4AfwB/4Af4Af8AD+AA/gAAAAH/gD/AP8AP/AA/gAP"
    "4AAAAAH8AP+AH+AD/gA/wAP4AAAAA/4A/wD/AB/4AP8AD+AAAAAB/AB/AB/gAf8A"
    "P8AD+AAAAAH8AP8A/wAP/AD/AA/gAAAAAfwAHgAf4AD/gB/gA/gAAAAAeAD/AP8A"
    "B/4Af4AP4AAAAAH8AAAAH+AAf8AP8AP4AAAAAAAA/wD/AAP/AD/AD+AAAAAB/AAA"
    "AB/gAD/wD/wD+AAAAAAAAP8A/wAB/8A/8A/gAAAAAfwAAAAf4AAf+Af+A/gAAAAA"
    "AAD/AP8AAP/gH/gP4AAAAAH8AAAAH+AAD/gD/gP4AAAAAAAA/wD/AAB/4A/4D+AA"
    "AAAB/AAAAB/gAAfwAfwD+AAAAAAAAP8A/wAAH8AH8A/gAAAAAfwAAAAf4AAD4AD4"
    "A/gAAAAAAAD/AP8AAA+AA+AP4AAAAAH8AAAAH+AAAcAAcAP4AAAAAAAA/wD/AAAH"
    "AAHAD+AAAAAAAAAAAAAAAACAACAAAAAAAAAAAAAAAAAAAgAAgAAAAA=="
)


def render_text_image(text: str, scale: int = 6, fg: int = 30,
                      bg: int = 235, padding: int = 12) -> RasterImage:
    """5x7 bitmap font se text draw karo (sirf bade akshar A-Z, 0-9).

    Chhote akshar bade me badal jate hain; font me na ho wo akshar
    ``ValueError`` deta hai — chup-chaap khaali jagah nahi banti.
    ``\\n`` se nayi line.
    """
    if scale < 1:
        raise ValueError("scale 1 ya usse bada hona chahiye")
    lines = text.upper().split("\n")
    for line in lines:
        for ch in line:
            if ch not in _FONT_5X7:
                raise ValueError(
                    f"bitmap font me akshar nahi hai: {ch!r} "
                    "(sirf A-Z, 0-9 aur kuch nishaan)")
    cols = max((len(line) for line in lines), default=0)
    width = padding * 2 + max(1, cols * 6 - 1) * scale
    height = padding * 2 + (len(lines) * 9 - 2) * scale
    px = bytearray([bg]) * (width * height)
    for li, line in enumerate(lines):
        for ci, ch in enumerate(line):
            glyph = _FONT_5X7[ch]
            for gy, row in enumerate(glyph):
                for gx, bit in enumerate(row):
                    if bit != "1":
                        continue
                    x0 = padding + (ci * 6 + gx) * scale
                    y0 = padding + (li * 9 + gy) * scale
                    for dy in range(scale):
                        start = (y0 + dy) * width + x0
                        px[start:start + scale] = bytes([fg]) * scale
    return RasterImage(width, height, 1, bytes(px))


def render_hindi_sample(fg: int = 30, bg: int = 235) -> RasterImage:
    """``नमस्ते भारत`` wali Devanagari strip (265x52) bitmap se kholo."""
    packed = base64.b64decode(_HINDI_BITS_B64)
    row_bytes = (_HINDI_W + 7) // 8
    px = bytearray([bg]) * (_HINDI_W * _HINDI_H)
    for y in range(_HINDI_H):
        for x in range(_HINDI_W):
            byte = packed[y * row_bytes + x // 8]
            if (byte >> (7 - x % 8)) & 1:
                px[y * _HINDI_W + x] = fg
    return RasterImage(_HINDI_W, _HINDI_H, 1, bytes(px))


def render_sample_image(noise_ratio: float = 0.0, seed: int = 8,
                        fg: int = 30, bg: int = 235) -> RasterImage:
    """Hindi + English ek hi test image me: upar Devanagari, neeche English.

    ``noise_ratio`` > 0 ho to utne hisse pixel par deterministic
    salt-and-pepper noise padta hai (seed fix hai, test dobara waisa
    hi banta hai) — preprocessing ka denoise asli noise par naapa
    ja sakta hai.
    """
    hindi = render_hindi_sample(fg=fg, bg=bg)
    english = render_text_image("HELLO SARIX\n12345", scale=6, fg=fg,
                                bg=bg, padding=0)
    gap, padding = 24, 16
    width = max(hindi.width, english.width) + 2 * padding
    height = hindi.height + gap + english.height + 2 * padding
    px = bytearray([bg]) * (width * height)

    def paste(src: RasterImage, ox: int, oy: int) -> None:
        for y in range(src.height):
            start = (oy + y) * width + ox
            px[start:start + src.width] = \
                src.pixels[y * src.width:(y + 1) * src.width]

    paste(hindi, padding, padding)
    paste(english, padding, padding + hindi.height + gap)
    if noise_ratio > 0:
        if not 0 < noise_ratio < 0.5:
            raise ValueError("noise_ratio 0 aur 0.5 ke beech hona chahiye")
        rng = random.Random(seed)
        for _ in range(int(width * height * noise_ratio)):
            px[rng.randrange(len(px))] = rng.choice((0, 255))
    return RasterImage(width, height, 1, bytes(px))


# ----------------------------------------------------------------------
# Asli OCR (hin+eng default)
# ----------------------------------------------------------------------

def run_ocr_bytes(data: bytes, lang: str = "hin+eng", psm: int = 6,
                  preprocess: bool = True, env=None, home=None,
                  found: dict | None = None) -> dict:
    """Image bytes ka asli OCR. Tesseract/language na ho to saaf mana.

    Netpbm input par ``preprocess_live`` chalta hai; dusra format
    (PNG/JPEG) seedha tesseract ko jata hai aur report me
    ``preprocessed=False`` + wajah saaf aati hai.
    """
    result = {"ok": False, "text": "", "engine": "none", "lang": lang,
              "error": None, "preprocessed": False,
              "preprocess_info": None, "tesseract": None,
              "install_hint": None}
    found = find_tesseract(env=env, home=home) if found is None else found
    result["tesseract"] = {
        "available": found["available"], "path": found["path"],
        "source": found["source"], "version": found["version"],
        "languages": found["languages"],
    }
    if not found["available"]:
        result["error"] = ("tesseract installed nahi — OCR unavailable, "
                           "text ghada nahi gaya")
        result["install_hint"] = found["install_hint"]
        return result
    wanted = [part for part in lang.split("+") if part]
    missing = [part for part in wanted
               if found["languages"] and part not in found["languages"]]
    if missing:
        result["error"] = (
            f"tesseract language pack ghayab hai: {', '.join(missing)} "
            f"(installed: {', '.join(found['languages']) or 'koi nahi'}) — "
            "OCR chalaya nahi gaya")
        result["install_hint"] = INSTALL_HINT
        return result
    payload = data
    if preprocess:
        if data[:2] in (b"P1", b"P2", b"P3", b"P4", b"P5", b"P6"):
            try:
                payload, info = preprocess_live(data)
                result["preprocessed"] = True
                result["preprocess_info"] = info
            except ValueError as exc:
                result["preprocess_info"] = {"skipped": str(exc)}
        else:
            result["preprocess_info"] = {
                "skipped": "preprocessing sirf Netpbm (PGM/PPM) par hai; "
                           "ye format seedha tesseract ko gaya"}
    env = os.environ if env is None else env
    cmd = [found["path"], "stdin", "stdout", "--psm", str(psm),
           "-l", lang]
    try:
        proc = subprocess.run(cmd, input=payload, capture_output=True,
                              timeout=_OCR_TIMEOUT_SECONDS,
                              env=_subprocess_env(env, found))
    except subprocess.TimeoutExpired:
        result.update(engine="tesseract",
                      error=f"tesseract OCR {_OCR_TIMEOUT_SECONDS}s me "
                            "poora nahi hua (timeout)")
        return result
    except OSError as exc:
        result.update(engine="tesseract",
                      error=f"tesseract chal nahi paya: {exc}")
        return result
    result["engine"] = "tesseract"
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        result["error"] = (f"tesseract fail hua (exit {proc.returncode})"
                           + (f": {detail}" if detail else ""))
        return result
    result["ok"] = True
    result["text"] = proc.stdout.decode("utf-8", "replace").strip()
    return result


def run_ocr_file(path, lang: str = "hin+eng", psm: int = 6,
                 preprocess: bool = True, env=None, home=None) -> dict:
    """File se OCR; file na mile to saaf error, nakli text nahi."""
    path_str = os.fspath(path)
    if not os.path.isfile(path_str):
        return {"ok": False, "text": "", "engine": "none", "lang": lang,
                "error": f"image file nahi mili: {path_str}",
                "preprocessed": False, "preprocess_info": None,
                "tesseract": None, "install_hint": None}
    with open(path_str, "rb") as fh:
        data = fh.read()
    return run_ocr_bytes(data, lang=lang, psm=psm,
                         preprocess=preprocess, env=env, home=home)
