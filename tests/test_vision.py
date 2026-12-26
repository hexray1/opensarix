"""Lane 4 (vision/OCR) ke test — stdlib unittest, offline."""

import binascii
import os
import shutil
import struct
import tempfile
import unittest
import zlib

from sarix.vision import VisionEngine, parse_image_header


def make_png(width=2, height=3):
    """Chhota lekin valid RGB PNG bytes banao (stdlib se)."""
    def chunk(tag, data):
        crc = binascii.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\xff\xff\xff" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def make_jpeg_header(width=640, height=480):
    """SOI + APP0 + SOF0 wala minimal JPEG header (parser test ke liye)."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
    sof0 = (
        b"\xff\xc0"
        + struct.pack(">H", 17)          # segment length
        + b"\x08"                        # precision
        + struct.pack(">HH", height, width)
        + b"\x03" + b"\x00" * 9          # 3 component
    )
    return b"\xff\xd8" + app0 + sof0 + b"\xff\xd9"


class TestHeaderParse(unittest.TestCase):
    def test_png_header_parse(self):
        info = parse_image_header(make_png(2, 3))
        self.assertEqual(info["format"], "png")
        self.assertEqual(info["width"], 2)
        self.assertEqual(info["height"], 3)

    def test_jpeg_header_parse(self):
        info = parse_image_header(make_jpeg_header(640, 480))
        self.assertEqual(info["format"], "jpeg")
        self.assertEqual(info["width"], 640)
        self.assertEqual(info["height"], 480)

    def test_unknown_format_sachha_none(self):
        info = parse_image_header(b"ye image nahi hai")
        self.assertIsNone(info["format"])
        self.assertIsNone(info["width"])
        self.assertIsNone(info["height"])

    def test_empty_bytes(self):
        info = parse_image_header(b"")
        self.assertIsNone(info["format"])


class TestChangedRegions(unittest.TestCase):
    def setUp(self):
        self.engine = VisionEngine(tesseract_path="")

    def test_same_bytes_no_change(self):
        data = make_png()
        regions = self.engine.changed_regions(data, data)
        self.assertEqual(regions, [])
        self.assertEqual(regions.ratio, 0.0)
        self.assertEqual(self.engine.diff_ratio(data, data), 0.0)

    def test_different_bytes_ratio_and_chunks(self):
        old = b"\x00" * 2048
        new = b"\x00" * 1024 + b"\xff" * 1024
        regions = self.engine.changed_regions(old, new)
        self.assertIsInstance(regions, list)
        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0]["index"], 1)
        self.assertEqual(regions[0]["start"], 1024)
        self.assertEqual(regions[0]["changed_bytes"], 1024)
        self.assertAlmostEqual(regions.ratio, 0.5)
        self.assertEqual(regions.changed_bytes, 1024)
        self.assertEqual(regions.total_bytes, 2048)

    def test_length_difference_counts_as_change(self):
        regions = self.engine.changed_regions(b"abc", b"abcdef")
        self.assertAlmostEqual(regions.ratio, 0.5)
        self.assertEqual(regions[0]["changed_bytes"], 3)

    def test_both_empty(self):
        regions = self.engine.changed_regions(b"", b"")
        self.assertEqual(regions, [])
        self.assertEqual(regions.ratio, 0.0)

    def test_custom_chunk_size(self):
        regions = self.engine.changed_regions(
            b"\x00" * 100, b"\x01" + b"\x00" * 99, chunk_size=10)
        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0]["index"], 0)
        self.assertAlmostEqual(regions.ratio, 0.01)

    def test_bad_chunk_size_raises(self):
        with self.assertRaises(ValueError):
            self.engine.changed_regions(b"a", b"b", chunk_size=0)


class TestDescribeImage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.png_path = os.path.join(self.tmp.name, "test.png")
        with open(self.png_path, "wb") as fh:
            fh.write(make_png(2, 3))

    def test_bina_tesseract_sachha_error_metadata_milta_hai(self):
        engine = VisionEngine(tesseract_path="")
        result = engine.describe_image(self.png_path)
        self.assertFalse(result["ok"])
        self.assertEqual(result["engine"], "none")
        self.assertEqual(result["text"], "")  # jhootha text kabhi nahi
        self.assertIn("tesseract installed nahi", result["error"])
        # Metadata phir bhi asli hai.
        self.assertEqual(result["format"], "png")
        self.assertEqual(result["width"], 2)
        self.assertEqual(result["height"], 3)
        self.assertGreater(result["size_bytes"], 0)

    def test_missing_file_error(self):
        engine = VisionEngine(tesseract_path="")
        result = engine.describe_image(
            os.path.join(self.tmp.name, "nahi-hai.png"))
        self.assertFalse(result["ok"])
        self.assertEqual(result["text"], "")
        self.assertIn("nahi mili", result["error"])

    def test_default_engine_tesseract_sach_batata_hai(self):
        engine = VisionEngine()
        # Wave 3: PATH ya user-space install dono sach hain
        if shutil.which("tesseract"):
            self.assertTrue(engine.ocr_available)
        result = engine.describe_image(self.png_path)
        if not engine.ocr_available:
            self.assertFalse(result["ok"])
            self.assertEqual(result["engine"], "none")
            self.assertEqual(result["text"], "")
        else:
            self.assertEqual(result["engine"], "tesseract")

    @unittest.skipUnless(__import__("sarix.ocr", fromlist=["detect_tesseract"]).detect_tesseract()["available"],
                         "tesseract installed nahi — asli OCR test skip")
    def test_asli_tesseract_chalta_hai(self):
        engine = VisionEngine()
        result = engine.describe_image(self.png_path)
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(result["engine"], "tesseract")
        self.assertIsNone(result["error"])
        self.assertIsInstance(result["text"], str)  # blank image = khaali ho sakta hai


class TestScreenshotStub(unittest.TestCase):
    def test_screenshot_not_implemented_saaf_message(self):
        engine = VisionEngine(tesseract_path="")
        with self.assertRaises(NotImplementedError) as ctx:
            engine.screenshot()
        self.assertIn("headless", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
