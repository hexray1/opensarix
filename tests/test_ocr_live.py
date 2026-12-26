"""Wave 3 Lane 8 (OCR live) ke test — stdlib unittest, offline.

Test image stdlib se banti hai (5x7 bitmap font + Devanagari strip).
Asli tesseract ho to Hindi+English OCR sach me chalta hai; na ho to
wo test skip hota hai aur unavailable wala sach test hota hai —
jhootha text kabhi pass nahi hota.
"""

import os
import shutil
import stat
import subprocess
import tempfile
import unittest

from sarix.ocr import RasterImage, encode_pgm, encode_ppm
from sarix.ocr_live import (
    add_border,
    count_isolated,
    find_tesseract,
    median_filter,
    pixel_stats,
    preprocess_live,
    remove_speckle,
    render_hindi_sample,
    render_sample_image,
    render_text_image,
    run_ocr_bytes,
    stretch_contrast_percentile,
    upscale,
)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def gray(width, height, values):
    return RasterImage(width, height, 1, bytes(values))


class TestPixelStats(unittest.TestCase):
    def test_stats_exact_number(self):
        stats = pixel_stats(gray(4, 1, (0, 100, 200, 255)))
        self.assertEqual(stats["min"], 0)
        self.assertEqual(stats["max"], 255)
        self.assertEqual(stats["mean"], 138.75)
        self.assertEqual(stats["unique_values"], 4)
        self.assertEqual(stats["black_ratio"], 0.5)  # 0 aur 100 < 128

    def test_stats_rgb_par_valueerror(self):
        with self.assertRaises(ValueError):
            pixel_stats(RasterImage(1, 1, 3, bytes((1, 2, 3))))


class TestPreprocessingStages(unittest.TestCase):
    def test_percentile_stretch_outlier_se_nahi_bigadta(self):
        # 98 pixel beech ke range me, 1 kaala + 1 safed outlier.
        values = [0, 255] + [100] * 49 + [150] * 49
        out = stretch_contrast_percentile(gray(10, 10, values),
                                          low_pct=5, high_pct=95)
        # p5=100, p95=150 hai, isliye 100->0 aur 150->255; outlier
        # 0/255 range nahi khaate (min-max stretch me kha jaate).
        self.assertEqual(out.pixels[2], 0)
        self.assertEqual(out.pixels[51], 255)

    def test_median_salt_noise_saaf_karta_hai(self):
        values = [255] * 25
        values[12] = 0  # beech me akela kaala pixel
        out = median_filter(gray(5, 5, values))
        self.assertEqual(out.pixels[12], 255)

    def test_count_isolated_aur_speckle(self):
        values = [255] * 25
        values[0] = 0    # akela (kona)
        values[12] = 0   # akela (beech)
        values[23] = 0   # jodi ka hissa
        values[24] = 0
        img = gray(5, 5, values)
        self.assertEqual(count_isolated(img), 2)
        cleaned, removed = remove_speckle(img)
        self.assertEqual(removed, 2)
        self.assertEqual(cleaned.pixels[23], 0)  # jodi bachi rehti hai
        self.assertEqual(cleaned.pixels[24], 0)

    def test_upscale_nearest_binary(self):
        out = upscale(gray(2, 1, (0, 255)), factor=3)
        self.assertEqual((out.width, out.height), (6, 3))
        self.assertEqual(out.pixels[:6], bytes((0, 0, 0, 255, 255, 255)))

    def test_upscale_bilinear_gray_beech_ki_value_deta_hai(self):
        out = upscale(gray(2, 1, (0, 200)), factor=2, method="bilinear")
        self.assertEqual((out.width, out.height), (4, 2))
        # Beech ke pixel 0 aur 200 ke beech hone chahiye, kinare paas.
        self.assertLess(out.pixels[0], out.pixels[1])
        self.assertLess(out.pixels[1], out.pixels[2])
        self.assertLess(out.pixels[2], out.pixels[3])

    def test_upscale_galat_factor_valueerror(self):
        with self.assertRaises(ValueError):
            upscale(gray(1, 1, (0,)), factor=0)

    def test_add_border_quiet_zone(self):
        out = add_border(gray(2, 2, (0, 0, 0, 0)), border=1)
        self.assertEqual((out.width, out.height), (4, 4))
        self.assertEqual(out.pixels[0], 255)
        self.assertEqual(out.pixels[1 * 4 + 1], 0)


class TestStdlibTestImage(unittest.TestCase):
    def test_english_bitmap_font_ink_ke_saath(self):
        img = render_text_image("HELLO SARIX", scale=6)
        stats = pixel_stats(img)
        self.assertGreater(stats["black_ratio"], 0.05)
        self.assertEqual((stats["min"], stats["max"]), (30, 235))

    def test_font_me_na_ho_wo_akshar_valueerror(self):
        with self.assertRaises(ValueError):
            render_text_image("HELLO~")

    def test_hindi_strip_size_aur_ink(self):
        img = render_hindi_sample()
        self.assertEqual((img.width, img.height), (265, 52))
        self.assertGreater(pixel_stats(img)["black_ratio"], 0.1)

    def test_sample_image_hindi_english_dono(self):
        img = render_sample_image()
        self.assertEqual((img.width, img.height), (422, 204))

    def test_sample_noise_deterministic_hai(self):
        a = render_sample_image(noise_ratio=0.01)
        b = render_sample_image(noise_ratio=0.01)
        self.assertEqual(a.pixels, b.pixels)
        self.assertNotEqual(a.pixels, render_sample_image().pixels)


class TestPreprocessLiveReport(unittest.TestCase):
    def test_noise_wali_image_par_number_ke_saath_report(self):
        data = encode_pgm(render_sample_image(noise_ratio=0.01))
        pgm, report = preprocess_live(data)
        self.assertTrue(pgm.startswith(b"P5\n"))
        self.assertEqual((report["width_in"], report["height_in"]),
                         (422, 204))
        # Noise sach me dikha, isliye median chala.
        self.assertGreater(report["isolated_pixels"], 100)
        self.assertTrue(report["median_applied"])
        # Height 204 > 40, auto-scale 1x (naap docs/OCR.md me hai).
        self.assertEqual(report["scale_used"], 1)
        stage_names = [s["stage"] for s in report["stages"]]
        self.assertEqual(
            stage_names,
            ["grayscale", "contrast_percentile", "median_denoise",
             "otsu_binarize", "upscale_1x", "border"])
        # Binarize ke baad sirf 0/255 bachte hain.
        binary_stage = report["stages"][3]
        self.assertEqual(binary_stage["unique_values"], 2)
        self.assertEqual((binary_stage["min"], binary_stage["max"]),
                         (0, 255))

    def test_saaf_image_par_median_nahi_chalta(self):
        _pgm, report = preprocess_live(
            encode_pgm(render_sample_image()))
        self.assertEqual(report["isolated_pixels"], 0)
        self.assertFalse(report["median_applied"])

    def test_chhoti_image_par_auto_upscale_2x(self):
        small = render_text_image("HELLO", scale=2, padding=4)
        self.assertLessEqual(small.height, 40)
        _pgm, report = preprocess_live(encode_pgm(small))
        self.assertEqual(report["scale_used"], 2)
        self.assertEqual(report["width_out"],
                         small.width * 2 + 24)  # 2x + border 12x2

    def test_zabardasti_scale_aur_rgb_input(self):
        rgb = RasterImage(4, 2, 3, bytes((255, 0, 0)) * 8)
        _pgm, report = preprocess_live(encode_ppm(rgb), scale=3)
        self.assertEqual(report["channels_in"], 3)
        self.assertEqual(report["scale_used"], 3)

    def test_galat_scale_valueerror(self):
        with self.assertRaises(ValueError):
            preprocess_live(encode_pgm(render_sample_image()), scale=0)


class TestFindTesseract(unittest.TestCase):
    def test_env_se_band(self):
        found = find_tesseract(env={"SARIX_TESSERACT": ""})
        self.assertFalse(found["available"])
        self.assertIn("band", found["install_hint"])

    def test_env_galat_path_par_fallback_nahi(self):
        found = find_tesseract(
            env={"SARIX_TESSERACT": "/nonexistent/tesseract"})
        self.assertFalse(found["available"])
        self.assertEqual(found["source"], "env")

    def test_khaali_home_aur_path_par_unavailable(self):
        with tempfile.TemporaryDirectory() as home:
            found = find_tesseract(env={"PATH": ""}, home=home)
        self.assertFalse(found["available"])
        self.assertIn("tesseract-ocr-hin", found["install_hint"])


class TestRunOcrUnavailable(unittest.TestCase):
    def test_tesseract_na_ho_to_text_ghada_nahi_jata(self):
        result = run_ocr_bytes(
            encode_pgm(render_sample_image()),
            env={"SARIX_TESSERACT": ""})
        self.assertFalse(result["ok"])
        self.assertEqual(result["text"], "")
        self.assertEqual(result["engine"], "none")
        self.assertIsNotNone(result["install_hint"])

    def test_ghayab_language_par_ocr_chalta_hi_nahi(self):
        fake_found = {
            "available": True, "path": "/nonexistent/tesseract",
            "source": "env", "version": "tesseract 0.0",
            "languages": ["eng"], "tessdata_prefix": None,
            "ld_library_path": None, "install_hint": None,
        }
        result = run_ocr_bytes(
            encode_pgm(render_sample_image()), lang="hin+eng",
            found=fake_found)
        self.assertFalse(result["ok"])
        self.assertIn("hin", result["error"])
        self.assertEqual(result["text"], "")


class TestFakeTesseractPlumbing(unittest.TestCase):
    """Nakli binary se sirf plumbing test hota hai, OCR quality nahi."""

    def test_stdin_stdout_aur_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = os.path.join(tmp, "tesseract")
            with open(fake, "w") as fh:
                fh.write(
                    "#!/bin/sh\n"
                    "if [ \"$1\" = \"--version\" ]; then "
                    "echo 'tesseract 9.9-fake'; exit 0; fi\n"
                    "if [ \"$1\" = \"--list-langs\" ]; then "
                    "printf 'List of available languages (2):\\n"
                    "eng\\nhin\\n'; exit 0; fi\n"
                    "cat > /dev/null\n"
                    "echo \"FAKE-OCR lang=$6 omp=$OMP_THREAD_LIMIT\"\n")
            os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
            found = find_tesseract(env={"SARIX_TESSERACT": fake})
            self.assertTrue(found["available"])
            self.assertEqual(found["languages"], ["eng", "hin"])
            result = run_ocr_bytes(
                encode_pgm(render_sample_image()), lang="hin+eng",
                env={"SARIX_TESSERACT": fake}, found=found)
            self.assertTrue(result["ok"])
            self.assertTrue(result["preprocessed"])
            self.assertIn("FAKE-OCR", result["text"])
            self.assertIn("omp=1", result["text"])


@unittest.skipUnless(
    (lambda f: f["available"] and "hin" in f["languages"]
     and "eng" in f["languages"])(find_tesseract()),
    "asli tesseract hin+eng ke saath installed nahi — "
    "scripts/install-ocr.sh chalao")
class TestLiveHindiEnglishOcr(unittest.TestCase):
    """Asli OCR: stdlib test image, 1% noise, preprocessing ke saath."""

    @classmethod
    def setUpClass(cls):
        cls.result = run_ocr_bytes(
            encode_pgm(render_sample_image(noise_ratio=0.01)),
            lang="hin+eng")

    def test_ocr_ok_aur_engine_tesseract(self):
        self.assertTrue(self.result["ok"], self.result["error"])
        self.assertEqual(self.result["engine"], "tesseract")
        self.assertTrue(self.result["preprocessed"])

    def test_hindi_sahi_padha(self):
        self.assertIn("नमस्ते", self.result["text"])
        self.assertIn("भारत", self.result["text"])

    def test_english_sahi_padha(self):
        self.assertIn("HELLO SARIX", self.result["text"])


class TestInstallScript(unittest.TestCase):
    def test_script_hai_sahi_syntax_aur_hin_pack_ke_saath(self):
        path = os.path.join(REPO, "scripts", "install-ocr.sh")
        with open(path) as fh:
            script = fh.read()
        self.assertIn("tesseract-ocr-hin", script)
        self.assertIn("pacman", script)
        self.assertIn("brew", script)
        self.assertIn("dpkg-deb -x", script)
        # sudo sirf chhapi hui hidayat me hai, chalaya kabhi nahi jata:
        # koi line sudo se shuru nahi hoti.
        for line in script.splitlines():
            self.assertFalse(line.strip().startswith("sudo "), line)
        sh = shutil.which("sh")
        if sh:
            proc = subprocess.run([sh, "-n", path],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
