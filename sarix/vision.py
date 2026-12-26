"""Sarix vision / OCR interface (Wave 1, Lane 4).

Sach ye hai:
- OCR sirf asli ``tesseract`` binary se hota hai (``shutil.which`` se
  dhoondha jata hai, 15 second timeout ke saath subprocess me chalta hai).
- Tesseract na mile to ``describe_image`` saaf error deta hai
  (``ok=False``, ``engine="none"``, khaali text). Jhootha OCR text kabhi
  nahi banaya jata.
- Image ka format/size (width/height) stdlib se PNG/JPEG header parse
  karke milta hai — koi bahari package nahi.
- ``changed_regions`` structured-first diff hai: do byte-stream ke beech
  byte-diff ratio aur badle hue chunk ki list. Ye screen-diff ka aadhaar
  hai, asli pixel-region samajh Wave 2 ka kaam hai.
- ``screenshot`` abhi stub hai: ye headless VM hai, asli screen nahi hai,
  isliye saaf ``NotImplementedError`` uthta hai.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess

__all__ = ["VisionEngine", "ChangedRegions", "parse_image_header"]

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# JPEG Start-Of-Frame marker (C4=DHT, C8=JPG, CC=DAC SOF nahi hain).
_JPEG_SOF_MARKERS = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
     0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)
# Header parse ke liye itne byte kaafi hain (JPEG SOF aam taur par shuru
# me hota hai; bade EXIF ke baad bhi is seema ke andar aa jata hai).
_HEADER_READ_BYTES = 1024 * 1024
_OCR_TIMEOUT_SECONDS = 15


class ChangedRegions(list):
    """Badle hue chunk ki list, saath me overall byte-diff ratio.

    ``list`` ka subclass hai taaki contract (``changed_regions -> list``)
    bhi poora ho aur ratio bhi ek hi return me mil jaye:

    - har element: ``{"index", "start", "end", "length",
      "changed_bytes", "ratio"}`` (us chunk ke andar ka ratio)
    - ``.ratio`` / ``.diff_ratio``: poore stream ka byte-diff ratio
      (badle byte / max(len(old), len(new)); dono khaali ho to 0.0)
    - ``.changed_bytes``: kul badle byte, ``.total_bytes``: denominator
    """

    def __init__(self, regions, ratio, changed_bytes, total_bytes):
        super().__init__(regions)
        self.ratio = ratio
        self.diff_ratio = ratio
        self.changed_bytes = changed_bytes
        self.total_bytes = total_bytes


def _parse_png(data: bytes) -> dict | None:
    if len(data) < 24 or not data.startswith(_PNG_SIGNATURE):
        return None
    # Signature (8) + chunk length (4) + "IHDR" (4), phir width/height
    # dono 4-byte big-endian, uske baad bit depth aur color type.
    if data[12:16] != b"IHDR":
        return {"format": "png", "width": None, "height": None}
    width, height = struct.unpack(">II", data[16:24])
    info = {"format": "png", "width": width, "height": height}
    if len(data) >= 26:
        info["bit_depth"] = data[24]
        info["color_type"] = data[25]
    return info


def _parse_jpeg(data: bytes) -> dict | None:
    if len(data) < 4 or data[0:2] != b"\xff\xd8":
        return None
    pos = 2
    size = len(data)
    while pos + 4 <= size:
        # Marker tak pahuncho: 0xFF, phir padding 0xFF chhodo.
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        while marker == 0xFF and pos + 2 < size:
            pos += 1
            marker = data[pos + 1]
        # Standalone marker (koi length nahi): RSTn, SOI, EOI, TEM.
        if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if pos + 4 > size:
            break
        seg_len = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if seg_len < 2:
            break
        if marker in _JPEG_SOF_MARKERS:
            # Segment: length(2) precision(1) height(2) width(2)
            if pos + 9 <= size:
                height, width = struct.unpack(
                    ">HH", data[pos + 5:pos + 9])
                return {
                    "format": "jpeg",
                    "width": width,
                    "height": height,
                    "precision": data[pos + 4],
                }
            break
        if marker == 0xDA:  # SOS: iske baad compressed data, SOF nahi milega
            break
        pos += 2 + seg_len
    return {"format": "jpeg", "width": None, "height": None}


def parse_image_header(data: bytes) -> dict:
    """Image bytes se format/width/height nikalo (sirf header parse).

    Pehchan na ho to ``{"format": None, "width": None, "height": None}``.
    """
    if not data:
        return {"format": None, "width": None, "height": None}
    for parser in (_parse_png, _parse_jpeg):
        info = parser(data)
        if info is not None:
            return info
    return {"format": None, "width": None, "height": None}


class VisionEngine:
    """OCR + image metadata + byte-diff.

    ``tesseract_path=None`` (default) matlab ``shutil.which("tesseract")``
    se khud dhoondho. Khaali string ``""`` matlab jaan-boojh kar OCR band
    (test ke liye). Koi path diya jaye to wahi binary use hogi.
    """

    def __init__(self, tesseract_path: str | None = None):
        self._tesseract_env = None
        if tesseract_path is None:
            try:
                from .ocr import detect_tesseract
                det = detect_tesseract()
                self._tesseract = det["path"] if det["available"] else None
                self._tesseract_env = det.get("env")
            except Exception:
                self._tesseract = shutil.which("tesseract")
        elif tesseract_path == "":
            self._tesseract = None
        else:
            self._tesseract = tesseract_path

    @property
    def ocr_available(self) -> bool:
        """Asli tesseract binary mila hai ya nahi."""
        return bool(self._tesseract)

    @property
    def engine(self) -> str:
        return "tesseract" if self._tesseract else "none"

    def image_info(self, path) -> dict:
        """File se format/width/height/size_bytes (OCR ke bina)."""
        path_str = os.fspath(path)
        with open(path_str, "rb") as fh:
            header = fh.read(_HEADER_READ_BYTES)
        info = parse_image_header(header)
        info["size_bytes"] = os.path.getsize(path_str)
        return info

    def describe_image(self, path, lang: str | None = None) -> dict:
        """Image ka OCR text + metadata.

        Return: ``{ok, text, engine, error, format, width, height,
        size_bytes}``. Tesseract na ho to ``ok=False``, ``text=""``,
        ``engine="none"`` aur saaf error — metadata phir bhi milta hai,
        lekin text kabhi ghada nahi jata.
        """
        path_str = os.fspath(path)
        result = {
            "ok": False,
            "text": "",
            "engine": "none",
            "error": None,
            "format": None,
            "width": None,
            "height": None,
            "size_bytes": None,
        }
        if not os.path.isfile(path_str):
            result["error"] = f"image file nahi mili: {path_str}"
            return result
        try:
            info = self.image_info(path_str)
        except OSError as exc:
            result["error"] = f"image padh nahi paya: {exc}"
            return result
        result.update({
            "format": info.get("format"),
            "width": info.get("width"),
            "height": info.get("height"),
            "size_bytes": info.get("size_bytes"),
        })

        if not self._tesseract:
            result["error"] = (
                "tesseract installed nahi — OCR Wave 2 me aayega; "
                "abhi sirf image metadata (format/size) mila hai, "
                "text ghada nahi gaya"
            )
            return result

        cmd = [self._tesseract, path_str, "stdout", "--psm", "6"]
        if lang:
            cmd += ["-l", lang]
        try:
            import os as _os
            _env = ({**_os.environ, **self._tesseract_env}
                    if getattr(self, "_tesseract_env", None) else None)
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=_OCR_TIMEOUT_SECONDS,
                env=_env,
            )
        except subprocess.TimeoutExpired:
            result["engine"] = "tesseract"
            result["error"] = (
                f"tesseract OCR {_OCR_TIMEOUT_SECONDS}s me poora nahi hua "
                "(timeout)"
            )
            return result
        except OSError as exc:
            result["engine"] = "tesseract"
            result["error"] = f"tesseract chal nahi paya: {exc}"
            return result

        result["engine"] = "tesseract"
        if proc.returncode != 0:
            detail = (proc.stderr or "").strip()
            result["error"] = (
                f"tesseract fail hua (exit {proc.returncode})"
                + (f": {detail}" if detail else "")
            )
            return result
        result["ok"] = True
        result["text"] = proc.stdout.strip()
        result["error"] = None
        return result

    def changed_regions(
        self, old: bytes, new: bytes, chunk_size: int = 1024
    ) -> ChangedRegions:
        """Do byte-stream ka diff: badle chunk ki list + ratio.

        Stream ko ``chunk_size`` ke tukdo me baant kar har tukda compare
        hota hai. Lambai alag ho to extra byte bhi badla hua gina jata
        hai. Ek jaise stream par khaali list aur ratio 0.0 milta hai.
        """
        if chunk_size <= 0:
            raise ValueError("chunk_size 0 se bada hona chahiye")
        old = bytes(old)
        new = bytes(new)
        total = max(len(old), len(new))
        if total == 0:
            return ChangedRegions([], 0.0, 0, 0)

        regions = []
        changed_total = 0
        for index, start in enumerate(range(0, total, chunk_size)):
            end = min(start + chunk_size, total)
            old_chunk = old[start:end]
            new_chunk = new[start:end]
            changed = 0
            for i in range(end - start):
                old_byte = old_chunk[i] if i < len(old_chunk) else None
                new_byte = new_chunk[i] if i < len(new_chunk) else None
                if old_byte != new_byte:
                    changed += 1
            if changed:
                changed_total += changed
                regions.append({
                    "index": index,
                    "start": start,
                    "end": end,
                    "length": end - start,
                    "changed_bytes": changed,
                    "ratio": changed / (end - start),
                })
        return ChangedRegions(
            regions, changed_total / total, changed_total, total)

    def diff_ratio(self, old: bytes, new: bytes) -> float:
        """Sirf byte-diff ratio chahiye to ye (0.0 = ek jaisa)."""
        return self.changed_regions(old, new).ratio

    def screenshot(self, path=None):
        """Asli screen capture — Wave 1 me nahi hai, saaf mana hai."""
        raise NotImplementedError(
            "screenshot abhi available nahi: ye headless VM hai, asli "
            "screen/display nahi hai — Wave 2 me display backend "
            "(X11/Wayland) ke saath aayega"
        )
