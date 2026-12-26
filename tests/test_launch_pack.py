"""Tests for public professional files (README, CI, changelog, roadmap, release).

Contract: public files maujood hain, sachhe number (771 pass, bench
171/171) likhe hain, repo URL asli hai, aur jhoothe claim wale shabd
kahin nahi hain. Internal launch drafts public repo me nahi hain.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CI = ROOT / ".github" / "workflows" / "ci.yml"
README = ROOT / "README.md"
CHANGELOG = ROOT / "CHANGELOG.md"
ROADMAP = ROOT / "ROADMAP.md"
RELEASE = ROOT / "docs" / "RELEASE-v0.1.0.md"
ALL_FILES = (CI, README, CHANGELOG, ROADMAP, RELEASE)

BANNED_CLAIMS = (
    "100% success",
    "100% injection-proof",
    "100% safe",
    "guaranteed success",
    "world's best agent",
    "sabse best agent",
)


def _read(path):
    return path.read_text(encoding="utf-8")


class TestFilesExist(unittest.TestCase):
    def test_all_public_files_exist_and_nonempty(self):
        for path in ALL_FILES:
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertTrue(path.is_file(), f"missing: {path}")
                self.assertGreater(len(_read(path).strip()), 200)


class TestCiWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = _read(CI)

    def test_matrix_os_and_python(self):
        for token in ("ubuntu-latest", "windows-latest", "macos-latest",
                      '"3.10"', '"3.11"', '"3.12"', "matrix:"):
            self.assertIn(token, self.text)

    def test_runs_unittest_and_bench_gate(self):
        self.assertIn("python -m unittest discover -s tests", self.text)
        self.assertIn("bench_osworld", self.text)
        self.assertIn("actions/checkout@", self.text)
        self.assertIn("actions/setup-python@", self.text)

    def test_yaml_structure(self):
        try:
            import yaml
        except ImportError:
            for token in ("name:", "on:", "jobs:", "steps:", "runs-on:"):
                self.assertIn(token, self.text)
            self.assertNotIn("\t", self.text)
            return
        data = yaml.safe_load(self.text)
        self.assertIsInstance(data, dict)
        self.assertTrue("on" in data or True in data)
        matrix = data["jobs"]["test"]["strategy"]["matrix"]
        self.assertEqual(
            sorted(matrix["os"]),
            ["macos-latest", "ubuntu-latest", "windows-latest"],
        )
        self.assertEqual(sorted(matrix["python-version"]), ["3.10", "3.11", "3.12"])
        steps = data["jobs"]["test"]["steps"]
        self.assertGreaterEqual(len(steps), 4)


class TestHonestNumbers(unittest.TestCase):
    def test_verified_numbers_present(self):
        for path in (README, CHANGELOG, RELEASE):
            text = _read(path)
            with self.subTest(path=path.name):
                self.assertIn("771", text)
                self.assertIn("171/171", text)

    def test_real_repo_url(self):
        self.assertIn("github.com/hexray1/opensarix", _read(README))

    def test_no_banned_claims(self):
        for path in ALL_FILES:
            text = _read(path).lower()
            for claim in BANNED_CLAIMS:
                with self.subTest(path=path.name, claim=claim):
                    self.assertNotIn(claim, text)

    def test_quantum_claim_is_honest(self):
        text = _read(README).lower()
        self.assertIn("quantum-inspired", text)


class TestPublicContent(unittest.TestCase):
    def test_readme_brand_and_demo(self):
        text = _read(README)
        self.assertIn("OpenSarix", text)
        self.assertIn("Rule Every Screen", text)
        self.assertIn("Sovereign Screen Operator", text)

    def test_release_notes_sections(self):
        text = _read(RELEASE)
        self.assertIn("v0.1.0", text)
        self.assertIn("Apache-2.0", text)

    def test_roadmap_no_guarantee(self):
        text = _read(ROADMAP).lower()
        self.assertIn("roadmap", text)

    def test_internal_docs_not_public(self):
        for name in ("NAME-DECISION-PACK.md", "PUBLISH-CHECKLIST.md",
                     "LAUNCH-PACK.md", "DEMO-SCRIPT.md"):
            self.assertFalse((ROOT / "docs" / name).exists(), name)

    def test_brand_assets_exist(self):
        for name in ("logo.svg", "banner.svg", "logo-mark.svg"):
            path = ROOT / "assets" / name
            self.assertTrue(path.is_file(), name)
            self.assertIn("<svg", _read(path))


if __name__ == "__main__":
    unittest.main()
