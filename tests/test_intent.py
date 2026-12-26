"""Lane 6 tests: sarix.intent.parse — Hinglish + English + Devanagari.

Run from repo root:  python3 -m unittest discover -s tests -v
                 or:  python3 -m unittest tests.test_intent -v
"""

import unittest

from sarix.intent import parse


class IntentCase(unittest.TestCase):
    def check(self, task, intent, slots=None, min_conf=None, max_conf=None):
        result = parse(task)
        self.assertEqual(result["intent"], intent, f"{task!r} -> {result}")
        self.assertEqual(result["raw"], task)
        self.assertIsInstance(result["slots"], dict)
        self.assertTrue(0.0 <= result["confidence"] <= 1.0)
        if slots is not None:
            self.assertEqual(result["slots"], slots, f"{task!r} -> {result}")
        if min_conf is not None:
            self.assertGreaterEqual(result["confidence"], min_conf, f"{task!r}")
        if max_conf is not None:
            self.assertLessEqual(result["confidence"], max_conf, f"{task!r}")
        return result


class TestFileFind(IntentCase):
    def test_hinglish(self):
        self.check("report file dhundho", "file_find", {"query": "report"}, 0.9)
        self.check("mujhe report file dhundho", "file_find", {"query": "report"}, 0.9)
        self.check(
            "annual report 2025 file dhundho",
            "file_find",
            {"query": "annual report 2025"},
            0.9,
        )
        self.check("report.pdf dhundho", "file_find",
                   {"query": "report.pdf", "filename": "report.pdf"}, 0.9)
        self.check("meri report kahan hai", "file_find", {"query": "report"}, 0.8)

    def test_english(self):
        self.check("find report.pdf", "file_find",
                   {"query": "report.pdf", "filename": "report.pdf"}, 0.9)
        self.check("search for annual report", "file_find",
                   {"query": "annual report"}, 0.9)
        self.check("where is the report file", "file_find", {"query": "report"}, 0.8)

    def test_devanagari_and_weak(self):
        self.check("रिपोर्ट फ़ाइल ढूंढो", "file_find", {"query": "रिपोर्ट"}, 0.9)
        self.check("फ़ाइल ढूंढो रिपोर्ट", "file_find", {"query": "रिपोर्ट"}, 0.9)
        # bare filename: weak signal only, confidence must stay low
        self.check("report.pdf", "file_find",
                   {"query": "report.pdf", "filename": "report.pdf"},
                   max_conf=0.6)


class TestFileRename(IntentCase):
    def test_hinglish(self):
        self.check("naam badlo purana.txt se naya.txt", "file_rename",
                   {"old": "purana.txt", "new": "naya.txt"}, 0.9)
        self.check("purana.txt ka naam badal ke naya.txt karo", "file_rename",
                   {"old": "purana.txt", "new": "naya.txt"}, 0.9)
        self.check("purana.txt ko rename karke naya.txt karo", "file_rename",
                   {"old": "purana.txt", "new": "naya.txt"}, 0.9)
        self.check("file rename karo purana.txt se naya.txt", "file_rename",
                   {"old": "purana.txt", "new": "naya.txt"}, 0.9)

    def test_english_and_devanagari(self):
        self.check("rename a.txt to b.txt", "file_rename",
                   {"old": "a.txt", "new": "b.txt"}, 0.9)
        self.check("rename file old.pdf to new.pdf", "file_rename",
                   {"old": "old.pdf", "new": "new.pdf"}, 0.9)
        self.check("नाम बदलो purana.txt से naya.txt", "file_rename",
                   {"old": "purana.txt", "new": "naya.txt"}, 0.9)
        # no "to": weaker, must not claim 0.9+
        self.check("rename purana.txt naya.txt", "file_rename",
                   {"old": "purana.txt", "new": "naya.txt"}, max_conf=0.8)


class TestMailDraft(IntentCase):
    def test_hinglish(self):
        self.check("mail draft karo rahul ko kal meeting hai", "mail_draft",
                   {"to": "rahul", "body": "kal meeting hai"}, 0.9)
        self.check("rahul ko ek mail draft karo ki kal meeting hai", "mail_draft",
                   {"to": "rahul", "body": "kal meeting hai"}, 0.9)
        self.check("mail likho priya ko report ready hai", "mail_draft",
                   {"to": "priya", "body": "report ready hai"}, 0.9)

    def test_english_and_devanagari(self):
        self.check(
            "draft email to rahul@example.com saying kal meeting hai",
            "mail_draft",
            {"to": "rahul@example.com", "body": "kal meeting hai"},
            0.9,
        )
        self.check("draft an email to rahul about tomorrow meeting",
                   "mail_draft", {"to": "rahul", "body": "tomorrow meeting"}, 0.9)
        self.check("मेल ड्राफ्ट करो राहुल को कल मीटिंग है", "mail_draft",
                   {"to": "राहुल", "body": "कल मीटिंग है"}, 0.9)
        # recipient but no body / no slots: confidence drops honestly
        self.check("draft email to rahul", "mail_draft", {"to": "rahul"}, 0.85)
        self.check("mail draft karo", "mail_draft", {}, max_conf=0.85)

    def test_send_is_not_draft(self):
        # "bhejo" = send; must not be silently downgraded to a draft
        self.check("mail bhejo rahul ko hi", "unknown", max_conf=0.5)


class TestWebExtract(IntentCase):
    def test_hinglish(self):
        self.check("website se data nikalo https://example.com/page",
                   "web_extract", {"url": "https://example.com/page"}, 0.9)
        self.check("https://example.com se price nikalo", "web_extract",
                   {"url": "https://example.com", "query": "price"}, 0.9)
        self.check("example.com se price nikalo", "web_extract",
                   {"url": "https://example.com", "query": "price"}, 0.9)
        # no URL: intent clear, slot missing -> below 0.9
        self.check("website se data nikalo", "web_extract", {}, max_conf=0.85)

    def test_english_and_weak(self):
        self.check("extract from https://example.com", "web_extract",
                   {"url": "https://example.com"}, 0.9)
        self.check("extract price from https://example.com", "web_extract",
                   {"url": "https://example.com", "query": "price"}, 0.9)
        self.check("वेबसाइट से डेटा निकालो https://example.com",
                   "web_extract", {"url": "https://example.com"}, 0.9)
        # bare URL / open-only: weak
        self.check("https://example.com", "web_extract",
                   {"url": "https://example.com"}, max_conf=0.6)
        self.check("website kholo https://example.com", "web_extract",
                   {"url": "https://example.com"}, max_conf=0.6)


class TestStop(IntentCase):
    def test_stop_variants(self):
        for task in ("ruk", "ruko", "ruk jao", "stop", "band karo",
                     "sarix ruk", "sarix, ruk jao please", "रुक", "बंद करो"):
            with self.subTest(task=task):
                self.check(task, "stop", {}, 0.9)

    def test_stop_wins_and_weak_cancel(self):
        self.check("ruk, report mat dhundho", "stop", {}, 0.85)
        self.check("cancel", "stop", {}, max_conf=0.85)


class TestFileList(IntentCase):
    def test_hinglish(self):
        self.check("files dikhao", "file_list", {}, 0.9)
        self.check("saari files dikhao", "file_list", {}, 0.9)
        self.check("documents ki files dikhao", "file_list",
                   {"path": "documents"}, 0.9)
        self.check("फ़ाइलें दिखाओ", "file_list", {}, 0.9)
        self.check("folder me kya hai", "file_list", {}, max_conf=0.85)

    def test_english(self):
        self.check("list files", "file_list", {}, 0.9)
        self.check("show me files", "file_list", {}, 0.9)
        self.check("list files in documents", "file_list",
                   {"path": "documents"}, 0.9)
        self.check("ls documents", "file_list", {"path": "documents"}, 0.8)


class TestUnknown(IntentCase):
    def test_unknown_cases(self):
        for task in ("kal mausam kaisa hoga", "ek gaana bajao",
                     "fetch report file", "band karo ye file", ""):
            with self.subTest(task=task):
                self.check(task, "unknown", max_conf=0.5)

    def test_negation_guard(self):
        result = self.check("report mat dhundho", "unknown", max_conf=0.5)
        self.assertTrue(result["slots"].get("negated"))

    def test_shape_always(self):
        for task in ("ruk", "kuch bhi", "find x.pdf"):
            result = parse(task)
            self.assertEqual(
                set(result), {"intent", "slots", "confidence", "raw"}
            )


if __name__ == "__main__":
    unittest.main()
