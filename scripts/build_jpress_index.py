"""Build the Historical Jewish Press (JPress) title index from NLI's title list.

NLI's newspaper site (nli.org.il/he/newspapers/titles) sits behind a
human-verification check, and the NLI Search API doesn't index the JPress
issues, so the title page is saved by hand from a browser (Safari .webarchive,
or "Web Page, Complete" .html) and parsed here:

  venv/bin/python scripts/build_jpress_index.py uploads/jrpess-title-list.webarchive

Writes holdings_search/jpress_titles.json (shipped with the app):
  [{"slug", "title", "language", "region", "country", "from", "to", "open"}, ...]
Each title's issues are at https://www.nli.org.il/he/newspapers/<slug>.
"open" is false for titles shown with a lock (readable only at NLI).
Rerun when NLI adds titles.
"""

import html as htmllib
import json
import plistlib
import re
import sys
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "holdings_search" / "jpress_titles.json"
BIDI = re.compile(r"[⁦-⁩‎‏‪-‮]")


def read_page(path):
    path = Path(path)
    if path.suffix == ".webarchive":
        main = plistlib.loads(path.read_bytes())["WebMainResource"]
        return main["WebResourceData"].decode(main.get("WebResourceTextEncodingName") or "utf-8", "replace")
    return path.read_text("utf-8", errors="replace")


def text(v):
    return re.sub(r"\s+", " ", BIDI.sub("", htmllib.unescape(v or ""))).strip()


def parse(page):
    rows = {}
    for div in BeautifulSoup(page, "html.parser").select("div.nli-title-browser-row"):
        a = div.select_one(".tt a[href]")
        m = re.search(r"/newspapers/([A-Za-z0-9_-]+)", a["href"]) if a else None
        if not m:
            continue
        cell = lambda c: text((div.select_one(f".{c}") or {}).get_text("") if div.select_one(f".{c}") else "")
        hidden = lambda c: cell(c).removeprefix(text((div.select_one(f".{c} .hiddeninitially") or {}).get_text("")
                                                     if div.select_one(f".{c} .hiddeninitially") else "")).strip()
        rows.setdefault(m.group(1), {
            "slug": m.group(1), "title": text(div.get("data-title")) or text(a.get_text("")),
            "language": text(div.get("data-language")), "region": text(div.get("data-region")),
            "country": hidden("co"), "from": text(div.get("data-first-date")), "to": text(div.get("data-last-date")),
            "open": div.get("data-accessible") == "1" and "locked" not in (div.select_one(".tt").get("class") or []),
        })
    return list(rows.values())


if __name__ == "__main__":
    rows = parse(read_page(sys.argv[1]))
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=0), "utf-8")
    print(f"Wrote {OUT.relative_to(ROOT)}: {len(rows)} titles, {sum(r['open'] for r in rows)} open online")
