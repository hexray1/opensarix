#!/usr/bin/env python3
"""Example 2 — Website data extract / Website se data nikalo.

Chalao / Run:
    python3 examples/02_website_data_extract.py
    python3 examples/02_website_data_extract.py https://example.com

Bina URL diye ek local demo page (sandbox ke andar) banta hai, taaki
example offline bhi hamesha chale. URL doge to asli page fetch hoga —
sirf read-only GET, koi click/login/form-submit nahi (Tier T0).
(Without a URL it builds a local demo page inside the sandbox, so it
always runs offline. With a URL it fetches that page read-only, T0.)
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sarix.browser_op import extract, fetch_page  # noqa: E402

DEMO_HTML = """<!doctype html>
<html><head><title>Demo Shop</title></head>
<body>
  <h1>Demo Shop</h1>
  <p>Price: Rs 499</p>
  <p>Stock: 12 pieces</p>
  <a href="buy.html">Buy now</a>
</body></html>
"""


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else None
    query = sys.argv[2] if len(sys.argv) > 2 else "price"

    with tempfile.TemporaryDirectory(prefix="sarix-example-") as tmp:
        if url is None:
            # Local demo page sandbox me / Local demo page in the sandbox.
            page = Path(tmp) / "shop.html"
            page.write_text(DEMO_HTML, encoding="utf-8")
            url = page.as_uri()
            print(f"Demo page (offline): {url}")
        else:
            print(f"Asli page / Live page: {url}")

        # 1) Poora page: title, text, links, forms.
        #    Whole page: title, text, links, forms.
        fetched = fetch_page(url)
        print(f"Title: {fetched['title']!r}  ok={fetched['ok']}")
        print(f"Links: {fetched['links']}")
        assert fetched["ok"], fetched

        # 2) Query se sirf kaam ki lines / Only lines matching the query.
        result = extract(url, query)
        print(f"Query {query!r} ke matches / matches: {result['matches']}")
        assert result["ok"], result
        if "shop.html" in url:  # demo page par match pakka hona chahiye
            assert result["matches"] == ["Price: Rs 499"], result

        print("OK — data nikal aaya, sirf padha gaya, kuch bheja nahi.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
