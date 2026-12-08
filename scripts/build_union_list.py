"""Build holdings_search/union_list.json from the OSU Union List of Digitized Jewish
Historic Newspapers, Periodicals and e-Journals, saved from a browser.

The site (library.osu.edu/projects/hebrew-lexicon/Jewish-Press.htm) asks every visitor
to pass a CAPTCHA since Nov. 2026, so it is not fetched by the tool. Open it in a
browser, and save each tab ("Latin script", "Hebraic script") as a Safari webarchive
into uploads/. Each title cell links the title's page at the depository; those links
are kept.

  venv/bin/python scripts/build_union_list.py 2026-11-25 uploads/Jewish-Press.webarchive [more.webarchive ...]

A tab missing from the saved pages is kept from the previous build (without links).
"""

import json
import plistlib
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from holdings_search.connectors.union_list import CACHE_FILE, Entry, parse_sheet   # noqa: E402
from holdings_search.normalize import is_hebrew_script                             # noqa: E402

LEGACY = ROOT / "cache" / "union_list.json"        # the last fetched copy (before the CAPTCHA)
JPRESS = ROOT / "holdings_search" / "jpress_titles.json"
JPRESS_URL = "https://www.nli.org.il/he/newspapers/{slug}"


def jpress_link(url, title):
    """The list's old JPress addresses (web.nli.org.il/sites/JPress/.../GBM.aspx, the Olive
    'pub=dertog' links on jpress.org.il) no longer open; JPress is now
    nli.org.il/he/newspapers/<code>. The code comes from the old link when it is one,
    else from the title in JPress's own list. Anything else is left as it was."""
    import re
    from holdings_search.normalize import hebrew_defective, normalize_title, similarity
    if not re.search(r"jpress", url, re.I):
        return url
    slugs = {r["slug"].lower(): r for r in json.loads(JPRESS.read_text("utf-8"))}
    m = re.search(r"[?&]pub=([A-Za-z0-9]+)", url) or re.search(r"/Pages/([A-Za-z0-9_\-]+)\.aspx", url, re.I)
    if m and m.group(1).lower() in slugs:
        return JPRESS_URL.format(slug=m.group(1).lower())
    t = normalize_title(re.sub(r"<[^>]*>", " ", title))         # "אונזער וועלט <וורשה, פולין>"
    score = lambda r: max(similarity(t, normalize_title(r["title"])),      # הבוקר / הבקר
                          similarity(hebrew_defective(t), hebrew_defective(normalize_title(r["title"]))))
    best = max(slugs.values(), key=score, default=None)
    if best and score(best) >= 95:
        return JPRESS_URL.format(slug=best["slug"])
    return url


def sheets(webarchive):
    """{'sheet002.htm': html, ...} from a saved webarchive (main page and frames)."""
    d = plistlib.load(open(webarchive, "rb"))
    res = [d["WebMainResource"]] + [s["WebMainResource"] for s in d.get("WebSubframeArchives", [])]
    res += [r for r in d.get("WebSubresources", []) if r.get("WebResourceMIMEType", "").startswith("text/html")]
    return {r["WebResourceURL"].rsplit("/", 1)[-1]: r["WebResourceData"].decode("utf-8", "replace") for r in res
            if "/Jewish-Press_files/sheet" in r.get("WebResourceURL", "")}


def main(date, *archives):
    pages = {}
    for a in archives:
        pages.update(sheets(a))
    seen, out = set(), []
    for name in sorted(pages):
        for e in parse_sheet(pages[name]):
            k = (e.title.lower(), e.place.lower(), e.years, e.depository.lower())
            if k not in seen:
                seen.add(k)
                out.append(e)
    # sheet001 is the "Hebraic script" tab, sheet002 "Latin script"
    for e in out:
        e.url = jpress_link(e.url, e.title) if e.url else e.url
    have_hebrew = "sheet001.htm" in pages
    kept = 0
    if not have_hebrew:
        old = []
        if CACHE_FILE.exists():
            old += json.loads(CACHE_FILE.read_text("utf-8")).get("entries", [])
        if LEGACY.exists():
            old += json.loads(LEGACY.read_text("utf-8"))
        for d in old:
            if is_hebrew_script(d["title"]):
                e = Entry(**{"url": "", **d})
                k = (e.title.lower(), e.place.lower(), e.years, e.depository.lower())
                if k not in seen:
                    seen.add(k)
                    out.append(e)
                    kept += 1
    CACHE_FILE.write_text(json.dumps({"date": date, "entries": [asdict(e) for e in out]}, ensure_ascii=False,
                                     indent=1), "utf-8")
    print(f"{len(out)} entries ({sum(1 for e in out if e.url)} with their own link) -> {CACHE_FILE}"
          + (f"; {kept} Hebrew-script entries kept from the previous copy (save the 'Hebraic script' tab "
             "to refresh them)" if kept else ""))


if __name__ == "__main__":
    main(sys.argv[1], *sys.argv[2:])
