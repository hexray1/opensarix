"""Offline tests for sarix.browser_op -- data: URLs and temp file:// only.

No network is touched: every fetch target is a data:text/html URL, a
temporary local file, or a mocked urlopen.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from sarix import browser_op
from sarix.browser_op import CDPClient, extract, fetch_page

HTML = """<!DOCTYPE html>
<html>
<head>
  <title>Sarix Test &amp; Page</title>
  <style>.hidden { color: red; }</style>
  <script>var secret = "script text must not appear";</script>
</head>
<body>
  <h1>Welcome to Sarix</h1>
  <p>First paragraph about browser fetching.</p>
  <p>Second paragraph mentions Pricing and plans.</p>
  <a href="https://example.com/about">About us</a>
  <a href="/relative/path">Relative link</a>
  <form action="/search" method="post">
    <input type="text" name="q">
    <input type="hidden" name="token" value="x">
    <select name="category"><option>All</option></select>
    <textarea name="notes"></textarea>
    <input type="submit" value="Go">
  </form>
  <form>
    <input name="email">
  </form>
</body>
</html>
"""


def data_url(html: str = HTML) -> str:
    return "data:text/html;charset=utf-8," + quote(html)


class FetchPageDataUrlTest(unittest.TestCase):
    def test_title_text_links_forms(self):
        page = fetch_page(data_url())
        self.assertTrue(page["ok"], page["error"])
        self.assertIsNone(page["error"])
        self.assertEqual(page["title"], "Sarix Test & Page")
        self.assertIn("Welcome to Sarix", page["text"])
        self.assertIn("First paragraph about browser fetching.", page["text"])
        # script/style content must not leak into visible text
        self.assertNotIn("script text must not appear", page["text"])
        self.assertNotIn("color: red", page["text"])

        hrefs = {link["text"]: link["href"] for link in page["links"]}
        self.assertEqual(hrefs["About us"], "https://example.com/about")
        # data: base cannot resolve relative refs; kept raw, not invented
        self.assertEqual(hrefs["Relative link"], "/relative/path")

        self.assertEqual(len(page["forms"]), 2)
        first, second = page["forms"]
        self.assertEqual(first["action"], "/search")
        self.assertEqual(first["method"], "POST")
        self.assertEqual(first["inputs"], ["q", "token", "category", "notes"])
        self.assertEqual(second["action"], "")
        self.assertEqual(second["method"], "GET")  # HTML default
        self.assertEqual(second["inputs"], ["email"])


class FetchPageFileUrlTest(unittest.TestCase):
    def test_temp_file_and_relative_link_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "page.html"
            path.write_text(HTML, encoding="utf-8")
            page = fetch_page(path.as_uri())
        self.assertTrue(page["ok"], page["error"])
        self.assertEqual(page["title"], "Sarix Test & Page")
        hrefs = {link["text"]: link["href"] for link in page["links"]}
        self.assertTrue(hrefs["Relative link"].endswith("/relative/path"))
        self.assertTrue(hrefs["Relative link"].startswith("file://"))
        self.assertTrue(page["forms"][0]["action"].endswith("/search"))


class ExtractTest(unittest.TestCase):
    def test_query_matches_lines_case_insensitive(self):
        result = extract(data_url(), "pricing")
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(result["query"], "pricing")
        self.assertEqual(
            result["matches"], ["Second paragraph mentions Pricing and plans."]
        )
        self.assertIn("Pricing", result["summary"])

    def test_query_no_match_is_ok_empty(self):
        result = extract(data_url(), "nonexistentword")
        self.assertTrue(result["ok"])
        self.assertEqual(result["matches"], [])
        self.assertEqual(result["summary"], "")

    def test_no_query_summary_first_2000_chars(self):
        long_html = "<html><head><title>Long</title></head><body><p>" + (
            "word " * 1000
        ) + "</p></body></html>"
        result = extract(data_url(long_html))
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(result["matches"], [])
        self.assertEqual(len(result["summary"]), 2000)
        self.assertTrue(result["summary"].startswith("word word"))


class ErrorHandlingTest(unittest.TestCase):
    def test_bad_urls_return_error_dict_not_raise(self):
        for bad in ["", "   ", "not a url", "ftp://example.com/x", "javascript:alert(1)"]:
            with self.subTest(url=bad):
                page = fetch_page(bad)
                self.assertFalse(page["ok"])
                self.assertTrue(page["error"])
                self.assertEqual(page["links"], [])
                self.assertEqual(page["forms"], [])

    def test_missing_file_error(self):
        page = fetch_page("file:///definitely/not/here-sarix-test.html")
        self.assertFalse(page["ok"])
        self.assertTrue(page["error"])

    def test_extract_propagates_fetch_error(self):
        result = extract("ftp://example.com/x", "anything")
        self.assertFalse(result["ok"])
        self.assertTrue(result["error"])
        self.assertEqual(result["matches"], [])


class RequestShapeTest(unittest.TestCase):
    def test_user_agent_and_timeout_sent(self):
        captured = {}

        class FakeResponse:
            headers = None

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, size=-1):
                return HTML.encode("utf-8")

            def geturl(self):
                return "https://example.com/"

        def fake_urlopen(request, timeout=None):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse()

        with patch.object(browser_op, "urlopen", fake_urlopen):
            page = fetch_page("https://example.com/")
        self.assertTrue(page["ok"], page["error"])
        self.assertEqual(captured["timeout"], 10)
        self.assertEqual(
            captured["request"].get_header("User-agent"), "Sarix/0.1"
        )
        # relative refs resolved against the final URL
        hrefs = {link["text"]: link["href"] for link in page["links"]}
        self.assertEqual(hrefs["Relative link"], "https://example.com/relative/path")


class CDPStubTest(unittest.TestCase):
    def test_all_methods_raise_not_implemented_wave2(self):
        client = CDPClient()
        calls = [
            lambda: client.connect(),
            lambda: client.navigate("https://example.com"),
            lambda: client.click("#go"),
            lambda: client.type_text("#q", "hello"),
            lambda: client.evaluate("1+1"),
            lambda: client.screenshot(),
            lambda: client.close(),
        ]
        for call in calls:
            with self.assertRaises(NotImplementedError) as ctx:
                call()
            self.assertIn("Wave 2", str(ctx.exception))
            self.assertIn("not implemented", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
