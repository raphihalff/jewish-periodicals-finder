"""Build holdings_search/loc_newspapers.json: the Yiddish, Hebrew and Ladino
newspapers digitized in the Library of Congress's Chronicling America.

The loc.gov JSON API is public but sits behind a Cloudflare check that lets the
server through and not every other address. The title lists are fetched from the
server (a handful of requests) and saved in cache/loc/ca_<language>.json:

  for lang in yiddish hebrew ladino; do
    ssh <server> "curl -s -A 'JewishPeriodicalsFinder/0.1' \
      'https://www.loc.gov/collections/chronicling-america/?fa=language:$lang&fo=json&c=1&at=facets'" \
      > cache/loc/ca_$lang.json
  done
  venv/bin/python scripts/build_loc_newspapers.py 2026-11-22

The facet "partof_title" names each newspaper with its place and years and counts
its digitized issues. The list gives romanized titles only; Hebrew-script forms
are added from HEBREW below so Hebrew-script searches find them too.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "holdings_search" / "loc_newspapers.json"
HEBREW = {"der morgen zshurnal": "דער מארגען זשורנאל", "yidishes ṭageblaṭṭ": "יידישעס טאגעבלאט",
          "yidishes ṭageblaṭ": "יידישעס טאגעבלאט", "der tog": "דער טאג", "der izraeliṭ": "דער איזראעליט"}
TITLE = re.compile(r"^(?P<title>.+?)\s*\((?P<place>[^()]+)\)\s*(?P<years>\d{4}.*)$")


def main(date):
    out = []
    for lang in ("yiddish", "hebrew", "ladino"):
        f = ROOT / "cache" / "loc" / f"ca_{lang}.json"
        if not f.exists():
            continue
        facets = json.loads(f.read_text("utf-8"))["facets"]
        for x in next((ff for ff in facets if ff["type"] == "partof_title"), {"filters": []})["filters"]:
            m = TITLE.match(x["title"])
            if not m:
                continue
            names = [t.strip() for t in re.split(r"\s*[=,]\s*", m["title"]) if t.strip()]
            heb = [HEBREW[n.lower()] for n in names if n.lower() in HEBREW]
            out.append({"title": names[0], "other_titles": names[1:], "title_hebrew": list(dict.fromkeys(heb)),
                        "place": m["place"], "years": m["years"].replace(" to ", "-"), "issues": x["count"],
                        "language": lang, "url": x["on"].replace("&fo=json", "").replace("?c=1&", "?")})
    OUT.write_text(json.dumps({"date": date, "titles": out}, ensure_ascii=False, indent=1), "utf-8")
    print(f"{len(out)} newspapers -> {OUT}")


if __name__ == "__main__":
    main(sys.argv[1])
