"""Tests for Lane 12 launch taiyaari files (Wave 3).

Contract: CI workflow + release notes + demo script + launch pack
maujood hain, Wave 2 ke sachhe number (472 pass, bench 125/125) likhe
hain, Wave 3 number ki jagah saaf placeholder hai (leader bharega),
aur jhoothe claim wale shabd kahin nahi hain. Kuch publish nahi hua --
ye tests sirf files ki imaandari check karte hain.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CI = ROOT / ".github" / "workflows" / "ci.yml"
RELEASE = ROOT / "docs" / "RELEASE-NOTES-v0.1.0.md"
DEMO = ROOT / "docs" / "DEMO-SCRIPT.md"
LAUNCH = ROOT / "docs" / "LAUNCH-PACK.md"
ALL_FILES = (CI, RELEASE, DEMO, LAUNCH)

# Jhoothe / inflated claim wale shabd -- launch files me kabhi nahi.
# (Negation me bhi nahi rakhe gaye hain, taaki ye check seedha rahe.)
BANNED_CLAIMS = (
    "quantum-powered",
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
    def test_all_launch_files_exist_and_nonempty(self):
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
                      '"3.11"', '"3.12"', "matrix:"):
            self.assertIn(token, self.text)

    def test_runs_unittest_and_bench_gate(self):
        self.assertIn("python -m unittest discover -s tests", self.text)
        self.assertIn("bench_osworld", self.text)
        self.assertIn("actions/checkout@", self.text)
        self.assertIn("actions/setup-python@", self.text)

    def test_yaml_structure(self):
        # yaml mile to asal parse; na mile to simple structure check.
        try:
            import yaml
        except ImportError:
            for token in ("name:", "on:", "jobs:", "steps:", "runs-on:"):
                self.assertIn(token, self.text)
            # Indentation sanity: tab YAML me allowed nahi.
            self.assertNotIn("\t", self.text)
            return
        data = yaml.safe_load(self.text)
        self.assertIsInstance(data, dict)
        # YAML 1.1 me `on:` True ban jata hai; GitHub ise sahi padhta hai.
        self.assertTrue("on" in data or True in data)
        matrix = data["jobs"]["test"]["strategy"]["matrix"]
        self.assertEqual(
            sorted(matrix["os"]),
            ["macos-latest", "ubuntu-latest", "windows-latest"],
        )
        self.assertEqual(sorted(matrix["python-version"]), ["3.11", "3.12"])
        steps = data["jobs"]["test"]["steps"]
        self.assertGreaterEqual(len(steps), 4)


class TestHonestNumbersAndPlaceholders(unittest.TestCase):
    def test_wave2_verified_numbers_present(self):
        for path in (RELEASE, DEMO, LAUNCH):
            text = _read(path)
            with self.subTest(path=path.name):
                self.assertIn("472", text)
                self.assertIn("125/125", text)

    def test_wave3_placeholder_present_everywhere(self):
        for path in ALL_FILES:
            with self.subTest(path=path.name):
                self.assertIn("771 pass", _read(path))  # Wave 3 number leader ne bhara

    def test_repo_url_placeholder_not_fake_url(self):
        for path in (RELEASE, DEMO, LAUNCH):
            with self.subTest(path=path.name):
                self.assertIn("[REPO-URL]", _read(path))

    def test_no_banned_claims(self):
        for path in ALL_FILES:
            text = _read(path).lower()
            for claim in BANNED_CLAIMS:
                with self.subTest(path=path.name, claim=claim):
                    self.assertNotIn(claim, text)


class TestLaunchContent(unittest.TestCase):
    def test_demo_hook_and_storyboard(self):
        text = _read(DEMO)
        self.assertIn("Bolte hi ho gaya", text)
        self.assertIn("60-second", text)
        self.assertIn("15-second", text)
        self.assertIn("replay", text.lower())

    def test_launch_pack_sections_and_rules(self):
        text = _read(LAUNCH)
        self.assertIn("Show HN", text)
        self.assertIn("Product Hunt", text)
        self.assertIn("Tagline", text)
        self.assertIn("X thread", text)
        # Niyam saaf likha hai: upvote maangna nahi, jhootha number nahi.
        self.assertIn("Upvote maangna nahi", text)
        self.assertIn("Jhootha number nahi", text)

    def test_release_notes_honest_sections(self):
        text = _read(RELEASE)
        self.assertIn("v0.1.0", text)
        self.assertIn("Kya chalta hai", text)
        self.assertIn("Kya NAHI chalta", text)
        self.assertIn("Apache-2.0", text)


if __name__ == "__main__":
    unittest.main()
