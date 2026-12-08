"""Build holdings_search/iyp_titles.json from the Index to Yiddish Periodicals
(yiddish-periodicals.co.il): every indexed periodical, and for those the index
marks as online, the links to the scans and how many issues they cover.

  1. In a browser, open the index's list of periodicals (papers, sorted A-Z) and
     save it as a Safari web archive (or HTML).
  2. venv/bin/python scripts/build_iyp_index.py uploads/<saved list>.webarchive

Step 2 reads the list, then fetches the page of each periodical carrying the
"links" icon (about 400; robots.txt allows it) slowly, caching each page in
cache/iyp/ so a rerun fetches only new ones. The article records themselves
(in NLI's catalog) are not used: that site blocks automated access.
"""

import html as H
import json
import plistlib
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "holdings_search" / "iyp_titles.json"
CACHE = ROOT / "cache" / "iyp"
DELAY = 2.5
UA = "JewishPeriodicalsFinder/0.1 (library research tool; periodical list check)"


def read_saved(path):
    p = Path(path)
    if p.suffix == ".webarchive":
        d = plistlib.load(open(p, "rb"))
        m = d["WebMainResource"]
        return m["WebResourceData"].decode(m.get("WebResourceTextEncodingName") or "utf-8", "replace")
    return p.read_text("utf-8", "replace")


def text(s):
    return H.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or ""))).strip()


def parse_list(page):
    out = []
    for b in re.split(r'<a class="link-paper-post"', page)[1:]:
        url = re.search(r'href="([^"]+)"', b).group(1)
        title = text(re.search(r"<h6>(.*?)</h6>", b, re.S).group(1))
        place = re.search(r'date-icon-paper">(.*?)</div>', b, re.S)
        years = re.search(r'copys-icon-paper">(.*?)</div>', b, re.S)
        clean = lambda m: text(re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S)) if m else ""
        out.append({"slug": url.rstrip("/").rsplit("/", 1)[-1], "url": url, "title": title,
                    "place": clean(place), "years": clean(years), "online": "links_icon" in b})
    return out


def fetch(url, slug):
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{slug}.html"
    if f.exists():
        return f.read_text("utf-8", "replace")
    r = requests.get(url, headers={"User-Agent": UA}, timeout=60)
    r.raise_for_status()
    f.write_text(r.text, "utf-8")
    time.sleep(DELAY)
    return r.text


def field(page, label):
    """Value under a mini-title such as 'צאָל איינסן' (number of entries)."""
    m = re.search(r'mini_title">\s*' + re.escape(label) + r'\s*</p>\s*<p[^>]*>(.*?)</p>', page, re.S)
    return text(m.group(1)) if m else ""


def parse_paper(page):
    links = []
    d = re.search(r'id="digital">(.*?)</div>', page, re.S)
    if d:
        for u, label in re.findall(r"""<a [^>]*href=['"]([^'"]+)['"][^>]*>(.*?)</a>""", d.group(1), re.S):
            links.append({"url": H.unescape(u), "host": urlparse(H.unescape(u)).netloc.lower().removeprefix("www."),
                          "coverage": text(label)})
    return {"links": links, "entries": field(page, "צאָל איינסן"),
            "fully_indexed": "אינדעקסירט אין גאַנצן" in text(page),
            "frequency": field(page, "פֿרעקווענץ"), "issues": field(page, "אַרויסגעגעבענע נומערן"),
            "first_last": field(page, "דאַטעס פֿון ערשטן און לעצטן נומער")}


def main(saved):
    rows = parse_list(read_saved(saved))
    online = [r for r in rows if r["online"]]
    print(f"{len(rows)} periodicals in the list, {len(online)} marked online")
    for i, r in enumerate(online, 1):
        try:
            r.update(parse_paper(fetch(r["url"], r["slug"])))
        except Exception as e:                       # keep going; a rerun retries uncached pages
            print(f"  {r['slug']}: {e}")
        if i % 25 == 0:
            print(f"  {i}/{len(online)}")
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=0), "utf-8")
    n_links = sum(1 for r in online if r.get("links"))
    print(f"wrote {OUT}: {len(rows)} titles, {n_links} with scan links")


if __name__ == "__main__":
    main(sys.argv[1])
