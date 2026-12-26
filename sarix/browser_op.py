"""Sarix browser operator (Wave 1): read-only page fetch and text extract.

What this module really does
----------------------------
``fetch_page(url)`` performs a single HTTP(S) GET (or reads a ``file://`` /
``data:text/html`` URL, which is how the offline tests work) with
``urllib`` and parses the result with ``html.parser``. It returns the page
title, cleaned visible text, links, and forms (action / method / input
names). ``extract(url, query)`` returns the lines of that text matching
``query``, or the first 2000 characters as a summary when no query is given.

What it does NOT do (no fake capability)
----------------------------------------
- No JavaScript execution: script-rendered content will be missing.
- No clicking, typing, form submission, login, cookies, or sessions.
  Forms are only *described*, never submitted.
- No real browser control. ``CDPClient`` below is an honest stub: every
  method raises ``NotImplementedError`` because Chrome DevTools Protocol
  control is Wave 2 work, not Wave 1.

Robots / safety note
--------------------
Wave 1 does not fetch or evaluate ``robots.txt`` and does not enforce any
site's terms of service, rate limits, or access controls. That
responsibility sits with the caller (Sarix core / policy layer and the
human approving the task): only fetch pages you are allowed to fetch,
respect robots.txt and site terms, keep request volume human-scale, and
never use this to bypass logins, paywalls, or bot protections. Only the
``http``, ``https``, ``file``, and ``data`` schemes are accepted; anything
else is rejected with an error instead of being opened. Note that
``file://`` reads local files, so the policy layer must gate which local
paths a task may read -- this module does not sandbox paths itself.
Responses larger than ``MAX_BYTES`` are truncated and flagged with
``"truncated": True`` rather than silently pretending to be complete.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

__all__ = ["fetch_page", "extract", "CDPClient", "USER_AGENT", "MAX_BYTES"]

USER_AGENT = "Sarix/0.1"
DEFAULT_TIMEOUT = 10  # seconds
MAX_BYTES = 5_000_000
_ALLOWED_SCHEMES = {"http", "https", "file", "data"}
_SKIP_TAGS = {"script", "style", "noscript", "svg", "head"}
_BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "br", "div", "dl", "dt",
    "dd", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2",
    "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol",
    "p", "pre", "section", "table", "td", "th", "tr", "ul",
}
_INPUT_TAGS = {"input", "textarea", "select", "button"}
_META_CHARSET_RE = re.compile(
    rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9._-]+)""", re.IGNORECASE
)


class _PageParser(HTMLParser):
    """Collect title, visible text lines, links, and forms from HTML."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.links: list[dict] = []
        self.forms: list[dict] = []
        self._in_title = False
        self._skip_depth = 0
        self._current_link: dict | None = None
        self._form_stack: list[dict] = []

    def _resolve(self, ref: str) -> str:
        # urljoin against a data: base produces nonsense; keep raw refs.
        if urlparse(self.base_url).scheme in {"http", "https", "file"}:
            return urljoin(self.base_url, ref)
        return ref

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attr = dict(attrs)
        if tag == "title":
            self._in_title = True
            return
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in _BLOCK_TAGS:
            self.text_parts.append("\n")
        if tag == "a":
            href = (attr.get("href") or "").strip()
            if href:
                self._current_link = {"text_parts": [], "href": self._resolve(href)}
        elif tag == "img" and self._current_link is not None:
            alt = (attr.get("alt") or "").strip()
            if alt:
                self._current_link["text_parts"].append(alt)
        elif tag == "form":
            action = (attr.get("action") or "").strip()
            self._form_stack.append(
                {
                    "action": self._resolve(action) if action else "",
                    "method": (attr.get("method") or "GET").strip().upper() or "GET",
                    "inputs": [],
                }
            )
        elif tag in _INPUT_TAGS and self._form_stack:
            name = (attr.get("name") or "").strip()
            if name:
                self._form_stack[-1]["inputs"].append(name)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
            return
        if tag in _SKIP_TAGS:
            if self._skip_depth:
                self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag in _BLOCK_TAGS:
            self.text_parts.append("\n")
        if tag == "a" and self._current_link is not None:
            text = " ".join(" ".join(self._current_link["text_parts"]).split())
            self.links.append({"text": text, "href": self._current_link["href"]})
            self._current_link = None
        elif tag == "form" and self._form_stack:
            self.forms.append(self._form_stack.pop())

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip_depth:
            return
        self.text_parts.append(data)
        if self._current_link is not None:
            self._current_link["text_parts"].append(data)

    def finish(self) -> None:
        """Flush unclosed <a>/<form> so malformed HTML still reports them."""
        if self._current_link is not None:
            text = " ".join(" ".join(self._current_link["text_parts"]).split())
            self.links.append({"text": text, "href": self._current_link["href"]})
            self._current_link = None
        while self._form_stack:
            self.forms.append(self._form_stack.pop(0))

    @property
    def title(self) -> str:
        return " ".join(" ".join(self.title_parts).split())

    @property
    def text(self) -> str:
        lines = [" ".join(line.split()) for line in "".join(self.text_parts).splitlines()]
        return "\n".join(line for line in lines if line)


def _empty_result(error: str) -> dict:
    return {
        "ok": False,
        "title": "",
        "text": "",
        "links": [],
        "forms": [],
        "truncated": False,
        "error": error,
    }


def _decode(raw: bytes, header_charset: str | None) -> str:
    charset = header_charset
    if not charset:
        match = _META_CHARSET_RE.search(raw[:4096])
        if match:
            charset = match.group(1).decode("ascii", errors="ignore")
    for candidate in (charset, "utf-8"):
        if not candidate:
            continue
        try:
            return raw.decode(candidate)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def fetch_page(url: str, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Fetch one page and return {ok, title, text, links, forms, truncated, error}.

    Read-only GET via urllib (10s timeout by default, ``Sarix/0.1``
    User-Agent). ``file://`` and ``data:text/html`` URLs work too, which is
    what makes the tests fully offline. Never raises for a bad URL or a
    network failure: the real error is reported in the ``error`` field
    with ``ok=False``.
    """
    if not isinstance(url, str) or not url.strip():
        return _empty_result(f"invalid URL: {url!r} (empty or not a string)")
    url = url.strip()
    scheme = urlparse(url).scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        return _empty_result(
            f"unsupported URL scheme {scheme!r} in {url!r}; "
            f"allowed schemes: {sorted(_ALLOWED_SCHEMES)}"
        )

    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.8,*/*;q=0.5",
        },
        method="GET",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
            headers = getattr(response, "headers", None)
            header_charset = None
            if headers is not None and hasattr(headers, "get_content_charset"):
                header_charset = headers.get_content_charset()
            final_url = response.geturl() if hasattr(response, "geturl") else url
    except HTTPError as exc:
        return _empty_result(f"HTTP {exc.code} {exc.reason} for {url}")
    except (URLError, OSError, ValueError) as exc:
        return _empty_result(f"{type(exc).__name__}: {exc} (url: {url})")
    except Exception as exc:  # honest error dict, never a crash to the caller
        return _empty_result(f"{type(exc).__name__}: {exc} (url: {url})")

    truncated = len(raw) > MAX_BYTES
    if truncated:
        raw = raw[:MAX_BYTES]
    html = _decode(raw, header_charset)

    parser = _PageParser(base_url=final_url or url)
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:
        return _empty_result(f"HTML parse failed for {url}: {type(exc).__name__}: {exc}")
    parser.finish()

    return {
        "ok": True,
        "title": parser.title,
        "text": parser.text,
        "links": parser.links,
        "forms": parser.forms,
        "truncated": truncated,
        "error": None,
    }


def extract(url: str, query: str | None = None, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Fetch ``url`` and extract text relevant to ``query``.

    With a query: ``matches`` holds every cleaned text line containing the
    query (case-insensitive) and ``summary`` is those lines joined. Without
    a query (or a blank one): ``matches`` is empty and ``summary`` is the
    first 2000 characters of the page text. A query with no matches is a
    successful empty result, not an error. Fetch failures return
    ``ok=False`` with the real error from :func:`fetch_page`.
    """
    page = fetch_page(url, timeout=timeout)
    query_text = query.strip() if isinstance(query, str) else ""
    if not page["ok"]:
        return {
            "ok": False,
            "url": url,
            "query": query_text or None,
            "title": "",
            "matches": [],
            "summary": "",
            "error": page["error"],
        }
    if query_text:
        needle = query_text.casefold()
        matches = [
            line for line in page["text"].splitlines() if needle in line.casefold()
        ]
        summary = "\n".join(matches)
    else:
        matches = []
        summary = page["text"][:2000]
    return {
        "ok": True,
        "url": url,
        "query": query_text or None,
        "title": page["title"],
        "matches": matches,
        "summary": summary,
        "error": None,
    }


class CDPClient:
    """Stub for Chrome DevTools Protocol browser control -- Wave 2, not built.

    Wave 1 has no real browser: no clicking, typing, screenshots, or JS
    evaluation. Every method raises ``NotImplementedError`` saying so,
    instead of pretending to work. Use :func:`fetch_page` / :func:`extract`
    for the read-only fetching that actually exists today.
    """

    _MESSAGE = (
        "CDP browser control is not implemented in Sarix Wave 1 "
        "(planned for Wave 2); use fetch_page()/extract() for read-only fetching"
    )

    def __init__(self, endpoint: str = "http://127.0.0.1:9222") -> None:
        self.endpoint = endpoint

    def connect(self) -> None:
        raise NotImplementedError(self._MESSAGE)

    def navigate(self, url: str) -> None:
        raise NotImplementedError(self._MESSAGE)

    def click(self, selector: str) -> None:
        raise NotImplementedError(self._MESSAGE)

    def type_text(self, selector: str, text: str) -> None:
        raise NotImplementedError(self._MESSAGE)

    def evaluate(self, expression: str) -> None:
        raise NotImplementedError(self._MESSAGE)

    def screenshot(self) -> None:
        raise NotImplementedError(self._MESSAGE)

    def close(self) -> None:
        raise NotImplementedError(self._MESSAGE)
