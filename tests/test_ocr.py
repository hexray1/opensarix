"""Wave 2 Lane 5 (OCR/screenshot) ke test — stdlib unittest, offline.

Test image khud banti hai (synthetic Netpbm). Tesseract/display na ho
to sach wala unavailable test hota hai, asli OCR skip-guard ke peeche.
"""

import os
import shutil
import tempfile
import unittest

from sarix.ocr import (
    OcrEngine,
    RasterImage,
    binarize,
    capture_screenshot,
    changed_pixel_regions,
    changed_regions,
    compare_images,
    detect_screenshot_backend,
    detect_tesseract,
    encode_pgm,
    encode_ppm,
    invert,
    ocr_image,
    otsu_threshold,
    parse_netpbm,
    preprocess,
    stretch_contrast,
    to_grayscale,
)
from sarix.vision import VisionEngine


def make_ppm(width=20, height=10, dark_cols=5):
    """Synthetic test image: halki background, baayein kaali patti (text jaisi)."""
    pixels = bytearray()
    for _y in range(height):
        for x in range(width):
            v = 30 if x < dark_cols else 240
            pixels += bytes((v, v, v))
    return encode_ppm(RasterImage(width, height, 3, bytes(pixels)))


def fake_which(present):
    return lambda name: f"/usr/bin/{name}" if name in present else None


class TestNetpbmParse(unittest.TestCase):
    def test_p6_binary_rgb(self):
        img = parse_netpbm(make_ppm(4, 2, dark_cols=1))
        self.assertEqual((img.width, img.height, img.channels), (4, 2, 3))
        self.assertEqual(img.pixels[:3], bytes((30, 30, 30)))
        self.assertEqual(img.pixels[3:6], bytes((240, 240, 240)))

    def test_p5_binary_gray_comment_ke_saath(self):
        data = b"P5\n# ye comment hai\n3 1\n255\n" + bytes((0, 128, 255))
        img = parse_netpbm(data)
        self.assertEqual(img.pixels, bytes((0, 128, 255)))
        self.assertEqual(img.channels, 1)

    def test_p3_ascii_rgb(self):
        img = parse_netpbm(b"P3\n2 1\n255\n255 0 0  0 255 0\n")
        self.assertEqual(img.pixels, bytes((255, 0, 0, 0, 255, 0)))

    def test_p2_ascii_gray(self):
        img = parse_netpbm(b"P2 3 1 255 10 20 30")
        self.assertEqual(img.pixels, bytes((10, 20, 30)))

    def test_maxval_scaling(self):
        # maxval 15: 15 -> 255, 7 -> 119 (round karke scale)
        img = parse_netpbm(b"P5\n2 1\n15\n" + bytes((15, 7)))
        self.assertEqual(img.pixels, bytes((255, 119)))

    def test_16bit_sample(self):
        data = b"P5\n2 1\n65535\n" + bytes((0xFF, 0xFF, 0x80, 0x00))
        img = parse_netpbm(data)
        self.assertEqual(img.pixels, bytes((255, 128)))

    def test_p4_pbm_kaala_safed_ulta_hota_hai(self):
        # PBM me 1 = kaala; hamari gray me kaala = 0
        img = parse_netpbm(b"P4\n8 1\n" + bytes((0b10101010,)))
        self.assertEqual(img.pixels,
                         bytes((0, 255, 0, 255, 0, 255, 0, 255)))

    def test_galat_magic_valueerror(self):
        with self.assertRaises(ValueError):
            parse_netpbm(b"\x89PNG\r\n\x1a\n kuch aur")

    def test_adhoora_data_valueerror(self):
        with self.assertRaises(ValueError):
            parse_netpbm(b"P5\n4 4\n255\n" + bytes((1, 2, 3)))

    def test_encode_decode_roundtrip(self):
        gray = RasterImage(3, 2, 1, bytes((0, 50, 100, 150, 200, 255)))
        self.assertEqual(parse_netpbm(encode_pgm(gray)).pixels, gray.pixels)
        rgb = RasterImage(2, 1, 3, bytes((1, 2, 3, 4, 5, 6)))
        self.assertEqual(parse_netpbm(encode_ppm(rgb)).pixels, rgb.pixels)


class TestPreprocessingMath(unittest.TestCase):
    def test_grayscale_bt601_exact(self):
        img = RasterImage(5, 1, 3, bytes((
            255, 0, 0,      # laal  -> 76
            0, 255, 0,      # hara  -> 150
            0, 0, 255,      # neela -> 29
            255, 255, 255,  # safed -> 255
            0, 0, 0,        # kaala -> 0
        )))
        self.assertEqual(to_grayscale(img).pixels,
                         bytes((76, 150, 29, 255, 0)))

    def test_grayscale_gray_par_noop(self):
        img = RasterImage(2, 1, 1, bytes((10, 200)))
        self.assertEqual(to_grayscale(img).pixels, bytes((10, 200)))

    def test_otsu_bimodal_threshold_beech_me(self):
        img = RasterImage(10, 10, 1, bytes([50] * 50 + [200] * 50))
        threshold = otsu_threshold(img)
        self.assertGreaterEqual(threshold, 50)
        self.assertLess(threshold, 200)
        binary = binarize(img)
        self.assertEqual(set(binary.pixels), {0, 255})
        self.assertEqual(binary.pixels.count(0), 50)

    def test_otsu_uniform_wahi_rang(self):
        img = RasterImage(4, 4, 1, bytes([180] * 16))
        self.assertEqual(otsu_threshold(img), 180)

    def test_binarize_uniform_safed_page_kaala_nahi_banta(self):
        safed = RasterImage(4, 4, 1, bytes([240] * 16))
        self.assertEqual(set(binarize(safed).pixels), {255})
        kaala = RasterImage(4, 4, 1, bytes([20] * 16))
        self.assertEqual(set(binarize(kaala).pixels), {0})

    def test_binarize_explicit_threshold(self):
        img = RasterImage(4, 1, 1, bytes((0, 100, 101, 255)))
        self.assertEqual(binarize(img, 100).pixels,
                         bytes((0, 0, 255, 255)))
        with self.assertRaises(ValueError):
            binarize(img, 300)

    def test_stretch_contrast_exact(self):
        img = RasterImage(3, 1, 1, bytes((50, 100, 150)))
        self.assertEqual(stretch_contrast(img).pixels,
                         bytes((0, 128, 255)))

    def test_stretch_contrast_uniform_unchanged(self):
        img = RasterImage(3, 1, 1, bytes((90, 90, 90)))
        self.assertEqual(stretch_contrast(img).pixels, bytes((90, 90, 90)))

    def test_invert(self):
        img = RasterImage(3, 1, 1, bytes((0, 100, 255)))
        self.assertEqual(invert(img).pixels, bytes((255, 155, 0)))

    def test_rgb_par_gray_fn_mana_karta_hai(self):
        rgb = RasterImage(1, 1, 3, bytes((1, 2, 3)))
        with self.assertRaises(ValueError):
            binarize(rgb)

    def test_preprocess_pipeline_synthetic_image(self):
        pgm, info = preprocess(make_ppm(20, 10, dark_cols=5))
        out = parse_netpbm(pgm)
        self.assertEqual((out.width, out.height, out.channels), (20, 10, 1))
        self.assertEqual(set(out.pixels), {0, 255})  # sirf kaala/safed
        self.assertEqual(info["channels_in"], 3)
        self.assertEqual(info["gray_min"], 30)
        self.assertEqual(info["gray_max"], 240)
        self.assertAlmostEqual(info["black_ratio"], 0.25)  # 5/20 column
        self.assertGreaterEqual(info["otsu_threshold"], 0)
        self.assertLess(info["otsu_threshold"], 255)


class TestTesseractDetection(unittest.TestCase):
    def test_detection_sach_which_se_match(self):
        detection = detect_tesseract()
        # Wave 3: PATH ya user-space install dono sach hain
        if shutil.which("tesseract"):
            self.assertTrue(detection["available"])
        if detection["available"]:
            self.assertTrue(detection["path"])
            self.assertIsNone(detection["install_hint"])
        else:
            self.assertIsNone(detection["path"])
            self.assertIn("apt install tesseract-ocr",
                          detection["install_hint"])

    def test_band_karke_unavailable_saaf(self):
        detection = detect_tesseract("")
        self.assertFalse(detection["available"])
        self.assertIsNone(detection["version"])
        self.assertEqual(detection["languages"], [])
        self.assertIn("optional", detection["install_hint"])

    def test_bina_tesseract_ocr_unavailable_jhootha_text_nahi(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "test.ppm")
            with open(path, "wb") as fh:
                fh.write(make_ppm())
            result = ocr_image(path, tesseract_path="",
                               preprocess_image=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["engine"], "none")
        self.assertEqual(result["text"], "")
        self.assertIn("unavailable", result["error"])
        self.assertIn("apt install", result["install_hint"])

    def test_missing_file_error(self):
        result = ocr_image("/nahi/hai/image.png", tesseract_path="")
        self.assertFalse(result["ok"])
        self.assertEqual(result["text"], "")
        self.assertIn("nahi mili", result["error"])

    def test_engine_class_sach(self):
        engine = OcrEngine(tesseract_path="")
        self.assertFalse(engine.available)
        self.assertEqual(engine.engine, "none")
        self.assertFalse(engine.detect()["available"])

    @unittest.skipUnless(__import__("sarix.ocr", fromlist=["detect_tesseract"]).detect_tesseract()["available"],
                         "tesseract installed nahi — asli OCR test skip")
    def test_asli_tesseract_preprocess_ke_saath(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "test.ppm")
            with open(path, "wb") as fh:
                fh.write(make_ppm())
            result = ocr_image(path, preprocess_image=True)
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(result["engine"], "tesseract")
        self.assertTrue(result["preprocessed"])
        self.assertIsInstance(result["text"], str)


class TestScreenshotBackend(unittest.TestCase):
    def test_headless_sach(self):
        backend = detect_screenshot_backend(env={}, which=fake_which(set()))
        self.assertEqual(backend["backend"], "headless")
        self.assertFalse(backend["available"])
        self.assertIsNone(backend["tool"])
        self.assertIn("headless", backend["reason"])

    def test_x11_scrot_preference(self):
        backend = detect_screenshot_backend(
            env={"DISPLAY": ":0"},
            which=fake_which({"scrot", "import", "xwd"}))
        self.assertEqual(backend["backend"], "x11")
        self.assertTrue(backend["available"])
        self.assertEqual(backend["tool"], "scrot")
        self.assertEqual(backend["tool_path"], "/usr/bin/scrot")

    def test_x11_import_fallback(self):
        backend = detect_screenshot_backend(
            env={"DISPLAY": ":0"}, which=fake_which({"import", "xwd"}))
        self.assertEqual(backend["tool"], "import")

    def test_x11_display_hai_tool_nahi(self):
        backend = detect_screenshot_backend(
            env={"DISPLAY": ":0"}, which=fake_which(set()))
        self.assertEqual(backend["backend"], "x11")
        self.assertFalse(backend["available"])
        self.assertIn("scrot", backend["install_hint"])

    def test_wayland_grim(self):
        backend = detect_screenshot_backend(
            env={"WAYLAND_DISPLAY": "wayland-1"},
            which=fake_which({"grim"}))
        self.assertEqual(backend["backend"], "wayland")
        self.assertTrue(backend["available"])
        self.assertEqual(backend["tool"], "grim")

    def test_wayland_tool_nahi(self):
        backend = detect_screenshot_backend(
            env={"WAYLAND_DISPLAY": "wayland-1"}, which=fake_which(set()))
        self.assertEqual(backend["backend"], "wayland")
        self.assertFalse(backend["available"])

    def test_dono_display_session_type_faisla(self):
        env = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-1",
               "XDG_SESSION_TYPE": "x11"}
        backend = detect_screenshot_backend(
            env=env, which=fake_which({"scrot", "grim"}))
        self.assertEqual(backend["backend"], "x11")
        env["XDG_SESSION_TYPE"] = "wayland"
        backend = detect_screenshot_backend(
            env=env, which=fake_which({"scrot", "grim"}))
        self.assertEqual(backend["backend"], "wayland")

    def test_asli_machine_ka_sach(self):
        backend = detect_screenshot_backend()
        if not os.environ.get("DISPLAY") \
                and not os.environ.get("WAYLAND_DISPLAY"):
            self.assertEqual(backend["backend"], "headless")
            self.assertFalse(backend["available"])

    def test_capture_headless_mana_nakli_file_nahi(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "shot.png")
            result = capture_screenshot(out, env={}, which=fake_which(set()))
            self.assertFalse(result["ok"])
            self.assertEqual(result["backend"], "headless")
            self.assertFalse(os.path.exists(out))  # nakli file nahi bani

    def test_capture_fake_runner_success(self):
        def runner(cmd, capture_output, timeout):
            with open(cmd[-1], "wb") as fh:
                fh.write(b"\x89PNG nakli-par-runner-ne-banayi")
            class Proc:
                returncode = 0
                stderr = b""
            return Proc()

        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "shot.png")
            result = capture_screenshot(
                out, env={"DISPLAY": ":0"},
                which=fake_which({"scrot"}), runner=runner)
            self.assertTrue(result["ok"], result["error"])
            self.assertEqual(result["tool"], "scrot")
            self.assertEqual(result["format"], "png")
            self.assertGreater(result["size_bytes"], 0)

    def test_capture_tool_fail_saaf_error(self):
        def runner(cmd, capture_output, timeout):
            class Proc:
                returncode = 1
                stderr = b"Can't open X display"
            return Proc()

        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "shot.png")
            result = capture_screenshot(
                out, env={"DISPLAY": ":0"},
                which=fake_which({"scrot"}), runner=runner)
            self.assertFalse(result["ok"])
            self.assertIn("exit 1", result["error"])
            self.assertIn("Can't open X display", result["error"])

    def test_capture_exit0_par_file_nahi_to_fail(self):
        def runner(cmd, capture_output, timeout):
            class Proc:
                returncode = 0
                stderr = b""
            return Proc()

        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "shot.png")
            result = capture_screenshot(
                out, env={"WAYLAND_DISPLAY": "wayland-1"},
                which=fake_which({"grim"}), runner=runner)
            self.assertFalse(result["ok"])
            self.assertIn("file nahi bani", result["error"])


class TestChangedRegionsJod(unittest.TestCase):
    def test_byte_diff_vision_se_wahi(self):
        old, new = b"\x00" * 2048, b"\x00" * 1024 + b"\xff" * 1024
        mine = changed_regions(old, new)
        vision = VisionEngine(tesseract_path="").changed_regions(old, new)
        self.assertEqual(list(mine), list(vision))
        self.assertEqual(mine.ratio, vision.ratio)
        self.assertAlmostEqual(mine.ratio, 0.5)

    def test_pixel_tile_diff_exact(self):
        old = RasterImage(32, 32, 1, bytes([255] * 1024))
        pixels = bytearray([255] * 1024)
        for y in range(16):
            for x in range(16):
                pixels[y * 32 + x] = 0
        new = RasterImage(32, 32, 1, bytes(pixels))
        diff = changed_pixel_regions(old, new, tile=16)
        self.assertEqual(len(diff["regions"]), 1)
        region = diff["regions"][0]
        self.assertEqual((region["x"], region["y"]), (0, 0))
        self.assertEqual(region["changed_pixels"], 256)
        self.assertAlmostEqual(diff["ratio"], 0.25)

    def test_pixel_tolerance_noise_gate(self):
        old = RasterImage(8, 8, 1, bytes([100] * 64))
        new = RasterImage(8, 8, 1, bytes([105] * 64))
        self.assertEqual(
            changed_pixel_regions(old, new, tolerance=10)["regions"], [])
        self.assertEqual(
            changed_pixel_regions(old, new, tolerance=4)["ratio"], 1.0)

    def test_pixel_size_alag_valueerror(self):
        old = RasterImage(8, 8, 1, bytes(64))
        new = RasterImage(16, 8, 1, bytes(128))
        with self.assertRaises(ValueError):
            changed_pixel_regions(old, new)

    def test_compare_images_netpbm_pixel_plus_byte(self):
        old = make_ppm(20, 10, dark_cols=5)
        new = make_ppm(20, 10, dark_cols=10)
        result = compare_images(old, new, tile=10)
        self.assertGreater(result["byte_ratio"], 0.0)
        self.assertIsNotNone(result["pixel"])
        # 5 extra kaale column x 10 row = 50 pixel, kul 200
        self.assertEqual(result["pixel"]["changed_pixels"], 50)
        self.assertAlmostEqual(result["pixel"]["ratio"], 0.25)

    def test_compare_images_ek_jaisa_zero(self):
        data = make_ppm()
        result = compare_images(data, data)
        self.assertEqual(result["byte_ratio"], 0.0)
        self.assertEqual(result["pixel"]["ratio"], 0.0)
        self.assertEqual(result["pixel"]["regions"], [])

    def test_compare_images_non_netpbm_byte_only_saaf_note(self):
        result = compare_images(b"\x89PNG purana", b"\x89PNG naya!!")
        self.assertGreater(result["byte_ratio"], 0.0)
        self.assertIsNone(result["pixel"])
        self.assertIn("pixel diff nahi", result["pixel_note"])

    def test_compare_images_size_alag_pixel_none(self):
        result = compare_images(make_ppm(20, 10), make_ppm(10, 10))
        self.assertIsNone(result["pixel"])
        self.assertIn("size alag", result["pixel_note"])


if __name__ == "__main__":
    unittest.main()
