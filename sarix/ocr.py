"""Sarix OCR + screenshot backend (Wave 2, Lane 5).

Sach ye hai:
- OCR sirf asli ``tesseract`` binary se hota hai (``shutil.which`` se
  dhoondha jata hai). Na mile to saaf ``ok=False`` / ``engine="none"`` /
  khaali text milta hai — jhootha OCR text kabhi nahi banaya jata.
- Tesseract **optional dependency** hai. Ye module kabhi kuch install
  nahi karta, sudo kabhi nahi chalata. Chahiye ho to khud lagao:
  Debian/Ubuntu ``sudo apt install tesseract-ocr tesseract-ocr-hin``,
  Fedora ``sudo dnf install tesseract tesseract-langpack-hin``,
  Arch ``sudo pacman -S tesseract tesseract-data-hin``,
  macOS ``brew install tesseract tesseract-lang``.
- Image preprocessing pure stdlib hai: Netpbm (PGM/PPM/PBM, P1-P6)
  parse, grayscale (BT.601 luma), contrast stretch, Otsu threshold,
  binarize, invert. PNG/JPEG decode stdlib me nahi hota, isliye
  preprocessing sirf Netpbm input par hai; PNG/JPEG seedha tesseract
  ko jata hai (tesseract khud decode karta hai).
- Screenshot backend detection env se hoti hai: ``WAYLAND_DISPLAY``
  ho to Wayland (``grim``), ``DISPLAY`` ho to X11 (``scrot`` /
  ImageMagick ``import`` / ``xwd``). Dono na ho to **headless** saaf
  report hota hai aur capture mana kar deta hai — nakli screenshot
  file kabhi nahi banti. Screenshot tools bhi optional hain:
  ``sudo apt install scrot`` (X11) / ``sudo apt install grim``
  (Wayland) — install karna user ka kaam hai, is module ka nahi.
- Changed-region detection ``sarix.vision`` se juda hai: byte-level
  diff wahi ``VisionEngine.changed_regions`` deta hai, aur is module
  ka pixel-tile diff uske upar asli image-region batata hai.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass

from sarix.vision import VisionEngine

__all__ = [
    "RasterImage",
    "OcrEngine",
    "detect_tesseract",
    "ocr_image",
    "parse_netpbm",
    "encode_pgm",
    "encode_ppm",
    "to_grayscale",
    "otsu_threshold",
    "binarize",
    "stretch_contrast",
    "invert",
    "preprocess",
    "detect_screenshot_backend",
    "capture_screenshot",
    "changed_regions",
    "changed_pixel_regions",
    "compare_images",
    "INSTALL_HINT",
]

INSTALL_HINT = (
    "tesseract optional dependency hai, installed nahi mila. "
    "Chahiye to khud lagao: Debian/Ubuntu "
    "'sudo apt install tesseract-ocr tesseract-ocr-hin', Fedora "
    "'sudo dnf install tesseract tesseract-langpack-hin', Arch "
    "'sudo pacman -S tesseract tesseract-data-hin', macOS "
    "'brew install tesseract tesseract-lang'. "
    "Sarix khud kabhi install/sudo nahi chalata."
)

_OCR_TIMEOUT_SECONDS = 30
_CAPTURE_TIMEOUT_SECONDS = 15

# X11 tool preference: scrot seedha PNG deta hai, import bhi, xwd raw
# XWD format deta hai (conversion alag se chahiye) isliye sabse peeche.
_X11_TOOLS = ("scrot", "import", "xwd")
_WAYLAND_TOOLS = ("grim",)


# ----------------------------------------------------------------------
# Raster image + Netpbm parse/encode (stdlib)
# ----------------------------------------------------------------------

@dataclass
class RasterImage:
    """Pixel raster: ``channels`` 1 = gray, 3 = RGB. Pixel 0-255."""

    width: int
    height: int
    channels: int
    pixels: bytes

    def __post_init__(self):
        expected = self.width * self.height * self.channels
        if len(self.pixels) != expected:
            raise ValueError(
                f"pixels {len(self.pixels)} byte, expected {expected} "
                f"({self.width}x{self.height}x{self.channels})"
            )


def _netpbm_tokens(data: bytes, count: int):
    """Header ke ``count`` token + unke baad ka offset nikalo.

    ``#`` comment line chhodi jati hai (Netpbm spec).
    """
    tokens = []
    pos = 0
    size = len(data)
    while len(tokens) < count:
        while pos < size and data[pos:pos + 1].isspace():
            pos += 1
        if pos < size and data[pos:pos + 1] == b"#":
            while pos < size and data[pos:pos + 1] not in b"\r\n":
                pos += 1
            continue
        if pos >= size:
            raise ValueError("Netpbm header adhoora hai")
        start = pos
        while pos < size and not data[pos:pos + 1].isspace() \
                and data[pos:pos + 1] != b"#":
            pos += 1
        tokens.append(data[start:pos])
    return tokens, pos


def parse_netpbm(data: bytes) -> RasterImage:
    """PGM/PPM/PBM (P1-P6) bytes parse karo, pixel 0-255 par scale karke.

    PBM (P1/P4) me 1 = kaala hota hai; yahan ulta karke gray banaya
    jata hai (kaala = 0, safed = 255) taaki baaki pipeline ek jaisi
    rahe. Galat/adhoora data par ``ValueError`` — guess kabhi nahi.
    """
    if len(data) < 2 or data[0:1] != b"P" or data[1:2] not in b"123456":
        raise ValueError("Netpbm nahi hai (magic P1-P6 chahiye)")
    kind = data[1] - ord("0")
    is_pbm = kind in (1, 4)
    channels = 3 if kind in (3, 6) else 1
    header_fields = 2 if is_pbm else 3  # width height [maxval]
    tokens, pos = _netpbm_tokens(data[2:], header_fields)
    try:
        width, height = int(tokens[0]), int(tokens[1])
        maxval = 1 if is_pbm else int(tokens[2])
    except ValueError as exc:
        raise ValueError(f"Netpbm header galat hai: {tokens!r}") from exc
    if width <= 0 or height <= 0 or maxval <= 0 or maxval > 65535:
        raise ValueError(
            f"Netpbm dimensions/maxval galat: {width}x{height} maxval={maxval}")
    count = width * height * channels
    body = data[2 + pos:]

    if kind in (1, 2, 3):  # ASCII
        if is_pbm:
            values = [int(ch) for ch in body.decode("ascii", "ignore")
                      if ch in "01"]
        else:
            values = [int(tok) for tok in body.split()]
        if len(values) < count:
            raise ValueError(
                f"Netpbm data adhoora: {len(values)} value, {count} chahiye")
        values = values[:count]
    else:  # binary P4/P5/P6 — header ke baad ek whitespace byte
        if body[:1].isspace():
            body = body[1:]
        if kind == 4:  # PBM: har row ceil(width/8) byte, MSB pehle
            row_bytes = (width + 7) // 8
            if len(body) < row_bytes * height:
                raise ValueError("PBM (P4) data adhoora hai")
            values = []
            for y in range(height):
                row = body[y * row_bytes:(y + 1) * row_bytes]
                for x in range(width):
                    values.append((row[x // 8] >> (7 - x % 8)) & 1)
        elif maxval > 255:  # 16-bit big-endian sample
            if len(body) < count * 2:
                raise ValueError("Netpbm 16-bit data adhoora hai")
            values = [(body[2 * i] << 8) | body[2 * i + 1]
                      for i in range(count)]
        else:
            if len(body) < count:
                raise ValueError(
                    f"Netpbm data adhoora: {len(body)} byte, {count} chahiye")
            values = list(body[:count])

    if is_pbm:
        pixels = bytes(0 if v else 255 for v in values)
    elif maxval == 255:
        pixels = bytes(min(v, 255) for v in values)
    else:  # 0..maxval -> 0..255, round karke
        pixels = bytes(
            min(255, (v * 255 + maxval // 2) // maxval) for v in values)
    return RasterImage(width, height, channels, pixels)


def encode_pgm(image: RasterImage) -> bytes:
    """Gray image ko binary PGM (P5) bytes banao (tesseract padh leta hai)."""
    if image.channels != 1:
        raise ValueError("PGM ke liye grayscale (channels=1) chahiye")
    header = f"P5\n{image.width} {image.height}\n255\n".encode("ascii")
    return header + image.pixels


def encode_ppm(image: RasterImage) -> bytes:
    """RGB image ko binary PPM (P6) bytes banao."""
    if image.channels != 3:
        raise ValueError("PPM ke liye RGB (channels=3) chahiye")
    header = f"P6\n{image.width} {image.height}\n255\n".encode("ascii")
    return header + image.pixels


# ----------------------------------------------------------------------
# Preprocessing math
# ----------------------------------------------------------------------

def to_grayscale(image: RasterImage) -> RasterImage:
    """RGB -> gray, BT.601 luma: Y = 0.299R + 0.587G + 0.114B (round)."""
    if image.channels == 1:
        return RasterImage(image.width, image.height, 1, image.pixels)
    if image.channels != 3:
        raise ValueError(f"channels={image.channels} support nahi hai")
    src = image.pixels
    out = bytearray(image.width * image.height)
    for i in range(len(out)):
        r, g, b = src[3 * i], src[3 * i + 1], src[3 * i + 2]
        out[i] = (299 * r + 587 * g + 114 * b + 500) // 1000
    return RasterImage(image.width, image.height, 1, bytes(out))


def _require_gray(image: RasterImage, fn: str) -> None:
    if image.channels != 1:
        raise ValueError(f"{fn} ke liye grayscale chahiye, pehle to_grayscale()")


def otsu_threshold(image: RasterImage) -> int:
    """Otsu threshold: between-class variance sabse zyada wala level.

    Uniform image (ek hi rang) par wahi rang lautta hai — alag karne
    ko kuch hai hi nahi. Bimodal image par threshold dono cluster ke
    beech padta hai.
    """
    _require_gray(image, "otsu_threshold")
    hist = [0] * 256
    for v in image.pixels:
        hist[v] += 1
    total = len(image.pixels)
    if total == 0:
        raise ValueError("khaali image par Otsu nahi chalta")
    sum_total = sum(i * hist[i] for i in range(256))
    best_threshold = image.pixels[0]
    best_variance = -1.0
    weight_bg = 0
    sum_bg = 0
    for level in range(256):
        weight_bg += hist[level]
        if weight_bg == 0:
            continue
        weight_fg = total - weight_bg
        if weight_fg == 0:
            break
        sum_bg += level * hist[level]
        mean_bg = sum_bg / weight_bg
        mean_fg = (sum_total - sum_bg) / weight_fg
        variance = weight_bg * weight_fg * (mean_bg - mean_fg) ** 2
        if variance > best_variance:
            best_variance = variance
            best_threshold = level
    return best_threshold


def binarize(image: RasterImage, threshold: int | None = None) -> RasterImage:
    """Gray -> sirf 0/255. ``threshold=None`` matlab Otsu khud chuno.

    Pixel > threshold = 255 (safed), warna 0 (kaala). Uniform image
    par Otsu ke paas alag karne ko kuch nahi hota, isliye poori image
    apne rang ke hisaab se safed (>=128) ya kaali (<128) banti hai —
    khaali safed page kaala nahi banta.
    """
    _require_gray(image, "binarize")
    if threshold is None:
        if image.pixels and min(image.pixels) == max(image.pixels):
            fill = 255 if image.pixels[0] >= 128 else 0
            return RasterImage(image.width, image.height, 1,
                               bytes([fill]) * len(image.pixels))
        threshold = otsu_threshold(image)
    if not 0 <= threshold <= 255:
        raise ValueError("threshold 0-255 ke beech hona chahiye")
    pixels = bytes(255 if v > threshold else 0 for v in image.pixels)
    return RasterImage(image.width, image.height, 1, pixels)


def stretch_contrast(image: RasterImage) -> RasterImage:
    """Min-max contrast stretch: sabse gehra 0, sabse halka 255.

    Uniform image jaisi hai waisi lautti hai (range 0 hai, baantna
    mumkin nahi — guess nahi kiya jata).
    """
    _require_gray(image, "stretch_contrast")
    if not image.pixels:
        return image
    lo, hi = min(image.pixels), max(image.pixels)
    if hi == lo:
        return RasterImage(image.width, image.height, 1, image.pixels)
    span = hi - lo
    pixels = bytes(
        ((v - lo) * 255 + span // 2) // span for v in image.pixels)
    return RasterImage(image.width, image.height, 1, pixels)


def invert(image: RasterImage) -> RasterImage:
    """Gray ulta karo: v -> 255 - v (dark-mode screenshot ke liye)."""
    _require_gray(image, "invert")
    return RasterImage(image.width, image.height, 1,
                       bytes(255 - v for v in image.pixels))


def preprocess(data: bytes) -> tuple[bytes, dict]:
    """Netpbm bytes -> OCR-ready PGM bytes + report.

    Pipeline: parse -> grayscale -> contrast stretch -> Otsu binarize.
    Report me asli number hain (threshold, pehle ka min/max, kaale
    pixel ka ratio) taaki caller andhere me na rahe.
    """
    image = parse_netpbm(data)
    gray = to_grayscale(image)
    before_min = min(gray.pixels) if gray.pixels else None
    before_max = max(gray.pixels) if gray.pixels else None
    stretched = stretch_contrast(gray)
    threshold = otsu_threshold(stretched)
    binary = binarize(stretched)  # uniform-safe Otsu binarize
    black = binary.pixels.count(0)
    info = {
        "width": image.width,
        "height": image.height,
        "channels_in": image.channels,
        "gray_min": before_min,
        "gray_max": before_max,
        "otsu_threshold": threshold,
        "black_ratio": black / len(binary.pixels) if binary.pixels else 0.0,
    }
    return encode_pgm(binary), info


# ----------------------------------------------------------------------
# Tesseract detection + OCR
# ----------------------------------------------------------------------

def detect_tesseract(path: str | None = None) -> dict:
    """Tesseract hai ya nahi — sach, bina install kiye.

    ``path=None`` matlab ``shutil.which("tesseract")``. ``path=""``
    matlab jaan-boojh kar band (test). Mila to version aur language
    list bhi asli binary se poochh kar aati hai.
    """
    extra_env = None
    if path is None:
        found = shutil.which("tesseract")
        if not found:
            # Wave 3: user-space install (~/.local/opt) bhi dekho
            try:
                from .ocr_live import find_tesseract, _subprocess_env
                live = find_tesseract()
                if live.get("available"):
                    found = live["path"]
                    full = _subprocess_env(os.environ, live)
                    extra_env = {k: full[k] for k in ("LD_LIBRARY_PATH","TESSDATA_PREFIX","OMP_THREAD_LIMIT") if k in full}
            except Exception:
                pass
    elif path == "":
        found = None
    else:
        found = path
    result = {
        "available": bool(found),
        "path": found,
        "version": None,
        "languages": [],
        "install_hint": None if found else INSTALL_HINT,
        "env": extra_env,
    }
    if not found:
        return result
    try:
        proc = subprocess.run([found, "--version"], capture_output=True,
                              text=True, timeout=10, env=({**os.environ, **extra_env} if extra_env else None))
        first = (proc.stdout or proc.stderr or "").strip().splitlines()
        result["version"] = first[0] if first else None
        proc = subprocess.run([found, "--list-langs"], capture_output=True,
                              text=True, timeout=10, env=({**os.environ, **extra_env} if extra_env else None))
        langs = [ln.strip() for ln in (proc.stdout or "").splitlines()
                 if ln.strip() and not ln.startswith("List of")]
        result["languages"] = langs
    except (OSError, subprocess.TimeoutExpired) as exc:
        result["available"] = False
        result["install_hint"] = f"tesseract mila par chala nahi: {exc}"
    return result


def _run_tesseract(binary: str, image_bytes: bytes,
                   lang: str | None, psm: int, env=None) -> dict:
    """Tesseract ko stdin se image do, stdout se text lo."""
    cmd = [binary, "stdin", "stdout", "--psm", str(psm)]
    if lang:
        cmd += ["-l", lang]
    try:
        proc = subprocess.run(cmd, input=image_bytes, capture_output=True,
                              timeout=_OCR_TIMEOUT_SECONDS, env=({**os.environ, **env} if env else None))
    except subprocess.TimeoutExpired:
        return {"ok": False, "text": "", "engine": "tesseract",
                "error": f"tesseract OCR {_OCR_TIMEOUT_SECONDS}s me "
                         "poora nahi hua (timeout)"}
    except OSError as exc:
        return {"ok": False, "text": "", "engine": "tesseract",
                "error": f"tesseract chal nahi paya: {exc}"}
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        return {"ok": False, "text": "", "engine": "tesseract",
                "error": f"tesseract fail hua (exit {proc.returncode})"
                         + (f": {detail}" if detail else "")}
    return {"ok": True,
            "text": proc.stdout.decode("utf-8", "replace").strip(),
            "engine": "tesseract", "error": None}


def ocr_image(path, lang: str | None = None, psm: int = 6,
              preprocess_image: bool = False,
              tesseract_path: str | None = None) -> dict:
    """Image file ka OCR. Tesseract na ho to saaf unavailable.

    ``preprocess_image=True`` sirf Netpbm (PGM/PPM) par chalta hai
    (stdlib PNG/JPEG decode nahi karta); dusre format par preprocessing
    chhod di jati hai aur report me ``preprocessed=False`` + wajah
    saaf likhi aati hai.
    """
    path_str = os.fspath(path)
    result = {"ok": False, "text": "", "engine": "none", "error": None,
              "preprocessed": False, "preprocess_info": None,
              "install_hint": None}
    if not os.path.isfile(path_str):
        result["error"] = f"image file nahi mili: {path_str}"
        return result
    detection = detect_tesseract(tesseract_path)
    if not detection["available"]:
        result["error"] = ("tesseract installed nahi — OCR unavailable, "
                           "text ghada nahi gaya")
        result["install_hint"] = detection["install_hint"]
        return result
    try:
        with open(path_str, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        result["error"] = f"image padh nahi paya: {exc}"
        return result
    if preprocess_image:
        try:
            data, info = preprocess(data)
            result["preprocessed"] = True
            result["preprocess_info"] = info
        except ValueError as exc:
            result["preprocess_info"] = {
                "skipped": f"preprocessing sirf Netpbm par hai: {exc}"}
    result.update(_run_tesseract(detection["path"], data, lang, psm, env=detection.get("env")))
    return result


# ----------------------------------------------------------------------
# Screenshot backend detection + capture
# ----------------------------------------------------------------------

def detect_screenshot_backend(env=None, which=shutil.which) -> dict:
    """Display backend ka sach: X11 / Wayland / headless.

    ``env`` aur ``which`` test ke liye inject ho sakte hain. Display
    ho par tool na ho to backend wahi rehta hai, ``available=False``
    aur wajah + optional install raasta saaf milta hai.
    """
    env = os.environ if env is None else env
    display = env.get("DISPLAY") or None
    wayland = env.get("WAYLAND_DISPLAY") or None
    session = (env.get("XDG_SESSION_TYPE") or "").lower() or None

    candidates = []
    for backend_name, tools in (("wayland", _WAYLAND_TOOLS),
                                ("x11", _X11_TOOLS)):
        for tool in tools:
            candidates.append({"backend": backend_name, "tool": tool,
                               "path": which(tool)})

    if wayland and display:
        # XWayland: session type faisla karta hai, warna Wayland pehle.
        backend = "x11" if session == "x11" else "wayland"
    elif wayland:
        backend = "wayland"
    elif display:
        backend = "x11"
    else:
        return {
            "backend": "headless", "available": False, "tool": None,
            "tool_path": None, "display": None, "wayland_display": None,
            "session_type": session, "candidates": candidates,
            "reason": "DISPLAY aur WAYLAND_DISPLAY dono nahi hain — ye "
                      "headless machine hai, asli screen hai hi nahi",
            "install_hint": None,
        }

    tools = _WAYLAND_TOOLS if backend == "wayland" else _X11_TOOLS
    chosen = next((t for t in tools if which(t)), None)
    if chosen is None:
        hint_tool = "grim" if backend == "wayland" else "scrot"
        return {
            "backend": backend, "available": False, "tool": None,
            "tool_path": None, "display": display,
            "wayland_display": wayland, "session_type": session,
            "candidates": candidates,
            "reason": f"{backend} display hai par screenshot tool "
                      f"({', '.join(tools)}) installed nahi",
            "install_hint": f"optional: 'sudo apt install {hint_tool}' "
                            "— Sarix khud install nahi karta",
        }
    return {
        "backend": backend, "available": True, "tool": chosen,
        "tool_path": which(chosen), "display": display,
        "wayland_display": wayland, "session_type": session,
        "candidates": candidates,
        "reason": f"{backend} display + {chosen} mila",
        "install_hint": None,
    }


def _capture_command(tool_path: str, tool: str, out_path: str) -> list:
    if tool == "grim":
        return [tool_path, out_path]
    if tool == "scrot":
        return [tool_path, "-o", out_path]  # -o = overwrite
    if tool == "import":
        return [tool_path, "-window", "root", out_path]
    if tool == "xwd":
        return [tool_path, "-root", "-silent", "-out", out_path]
    raise ValueError(f"anjaan screenshot tool: {tool}")


def capture_screenshot(path, env=None, which=shutil.which,
                       runner=subprocess.run) -> dict:
    """Asli screenshot lo — backend/tool na ho to saaf mana, nakli file nahi.

    ``xwd`` raw XWD format deta hai (PNG nahi); report me ``format``
    saaf batata hai taaki caller galat ummeed na rakhe.
    """
    out_path = os.fspath(path)
    backend = detect_screenshot_backend(env=env, which=which)
    result = {"ok": False, "path": None, "backend": backend["backend"],
              "tool": backend["tool"], "format": None, "size_bytes": None,
              "error": None}
    if not backend["available"]:
        result["error"] = backend["reason"]
        if backend.get("install_hint"):
            result["error"] += f" ({backend['install_hint']})"
        return result
    cmd = _capture_command(backend["tool_path"], backend["tool"], out_path)
    try:
        proc = runner(cmd, capture_output=True,
                      timeout=_CAPTURE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        result["error"] = (f"{backend['tool']} "
                           f"{_CAPTURE_TIMEOUT_SECONDS}s me poora nahi hua")
        return result
    except OSError as exc:
        result["error"] = f"{backend['tool']} chal nahi paya: {exc}"
        return result
    if proc.returncode != 0:
        detail = (proc.stderr or b"")
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        result["error"] = (f"{backend['tool']} fail hua "
                           f"(exit {proc.returncode})"
                           + (f": {detail.strip()}" if detail.strip() else ""))
        return result
    if not os.path.isfile(out_path) or os.path.getsize(out_path) == 0:
        result["error"] = (f"{backend['tool']} exit 0 par file nahi bani "
                           "ya khaali hai — screenshot sach me nahi hua")
        return result
    result.update({
        "ok": True, "path": out_path,
        "format": "xwd" if backend["tool"] == "xwd" else "png",
        "size_bytes": os.path.getsize(out_path), "error": None,
    })
    return result


# ----------------------------------------------------------------------
# Changed regions — vision.py se juda hua
# ----------------------------------------------------------------------

def changed_regions(old: bytes, new: bytes, chunk_size: int = 1024):
    """Byte-level diff — seedha ``VisionEngine.changed_regions`` (Wave 1).

    Wahi ``ChangedRegions`` list + ``.ratio`` milta hai; yahan sirf
    OCR/screenshot lane ka darwaza hai, dusri implementation nahi.
    """
    return VisionEngine(tesseract_path="").changed_regions(
        old, new, chunk_size=chunk_size)


def changed_pixel_regions(old: RasterImage, new: RasterImage,
                          tile: int = 16, tolerance: int = 0) -> dict:
    """Pixel-tile diff: kaun se tile badle, kitna badle.

    Dono gray aur ek size ke hone chahiye — warna ``ValueError``
    (compare_images byte-diff par girta hai, yahan guess nahi).
    ``tolerance`` se chhota farak badlav nahi gina jata (noise gate).
    """
    _require_gray(old, "changed_pixel_regions")
    _require_gray(new, "changed_pixel_regions")
    if (old.width, old.height) != (new.width, new.height):
        raise ValueError(
            f"size alag hai: {old.width}x{old.height} vs "
            f"{new.width}x{new.height}")
    if tile <= 0:
        raise ValueError("tile 0 se bada hona chahiye")
    if tolerance < 0:
        raise ValueError("tolerance negative nahi ho sakta")
    regions = []
    changed_total = 0
    for ty in range(0, old.height, tile):
        for tx in range(0, old.width, tile):
            tw = min(tile, old.width - tx)
            th = min(tile, old.height - ty)
            changed = 0
            for y in range(ty, ty + th):
                base = y * old.width
                for x in range(tx, tx + tw):
                    if abs(old.pixels[base + x]
                           - new.pixels[base + x]) > tolerance:
                        changed += 1
            if changed:
                changed_total += changed
                regions.append({
                    "x": tx, "y": ty, "width": tw, "height": th,
                    "changed_pixels": changed,
                    "ratio": changed / (tw * th),
                })
    total = old.width * old.height
    return {
        "regions": regions,
        "changed_pixels": changed_total,
        "total_pixels": total,
        "ratio": changed_total / total if total else 0.0,
    }


def compare_images(old_data: bytes, new_data: bytes,
                   tile: int = 16, tolerance: int = 0) -> dict:
    """Do image ka poora diff: byte ratio (vision) + pixel regions (yahan).

    Dono Netpbm aur ek size ke ho to pixel-tile regions milte hain.
    Na ho to ``pixel=None`` aur wajah saaf — byte ratio phir bhi asli hai.
    """
    byte_diff = changed_regions(old_data, new_data)
    result = {
        "byte_ratio": byte_diff.ratio,
        "byte_regions": list(byte_diff),
        "pixel": None,
        "pixel_note": None,
    }
    try:
        old_img = to_grayscale(parse_netpbm(old_data))
        new_img = to_grayscale(parse_netpbm(new_data))
    except ValueError as exc:
        result["pixel_note"] = f"pixel diff nahi: {exc}"
        return result
    if (old_img.width, old_img.height) != (new_img.width, new_img.height):
        result["pixel_note"] = (
            f"pixel diff nahi: size alag hai "
            f"{old_img.width}x{old_img.height} vs "
            f"{new_img.width}x{new_img.height}")
        return result
    result["pixel"] = changed_pixel_regions(
        old_img, new_img, tile=tile, tolerance=tolerance)
    return result


# ----------------------------------------------------------------------
# Ek darwaza: OcrEngine
# ----------------------------------------------------------------------

class OcrEngine:
    """OCR + preprocessing + screenshot + diff, ek jagah.

    ``tesseract_path`` ka matlab ``detect_tesseract`` jaisa hi hai
    (None = which se dhoondho, "" = jaan-boojh kar band).
    """

    def __init__(self, tesseract_path: str | None = None):
        self._tesseract_path = tesseract_path
        self._detection = detect_tesseract(tesseract_path)

    @property
    def available(self) -> bool:
        return self._detection["available"]

    @property
    def engine(self) -> str:
        return "tesseract" if self.available else "none"

    def detect(self) -> dict:
        return dict(self._detection)

    def ocr(self, path, lang: str | None = None, psm: int = 6,
            preprocess_image: bool = False) -> dict:
        return ocr_image(path, lang=lang, psm=psm,
                         preprocess_image=preprocess_image,
                         tesseract_path=self._tesseract_path)

    def screenshot_backend(self, env=None) -> dict:
        return detect_screenshot_backend(env=({**os.environ, **env} if env else None))

    def capture(self, path, env=None) -> dict:
        return capture_screenshot(path, env=({**os.environ, **env} if env else None))

    def changed_regions(self, old: bytes, new: bytes,
                        chunk_size: int = 1024):
        return changed_regions(old, new, chunk_size=chunk_size)

    def compare(self, old_data: bytes, new_data: bytes,
                tile: int = 16, tolerance: int = 0) -> dict:
        return compare_images(old_data, new_data,
                              tile=tile, tolerance=tolerance)
