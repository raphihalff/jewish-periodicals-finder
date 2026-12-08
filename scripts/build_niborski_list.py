"""Build holdings_search/niborski_titles.json from Eliezer Niborski's list of
digitized Yiddish periodicals (uploads/niborski_sources.txt, sent Nov. 2026).

He agreed to their use in the public tool.

The file is plain text, one entry per block:
    טיטל (שטאָט, יאָרן)
    https://…
    [coverage note]          optional
    (other note)             optional
Only links to the periodical itself are kept. Links to a whole collection's front
page or search (HebrewBooks' home page, the Library of Congress newspaper index)
are collection-level: those sites belong on CONNECTOR_CANDIDATES.md instead.

  venv/bin/python scripts/build_niborski_list.py uploads/niborski_sources.txt 2026-11-22
"""

import json
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "holdings_search" / "niborski_titles.json"
HEAD = re.compile(r"^(?P<title>[^()\n]+?)\s*\((?:(?P<place>[^,()]+),\s*)?(?P<years>\d{4}[\d–\-]*)\)\s*(?P<rest>.*)$")
PLACE_FIXES = {"וואַשע": "וואַרשע"}      # a typo in the list (Warsaw)
# alternative titles given inside notes, e.g. 'unter dem titl: Mosaisk Ugeblad', „די נײַע צײַט“
ALT_LATIN = re.compile(r"(?:טיטל:|title:)\s*([A-ZÆØÅ][\wæøå]+(?:\s+[A-ZÆØÅa-zæøå][\wæøå]+)*)")
ALT_QUOTED = re.compile(r"„([^“”]+)[“”]")
COLLECTION_ONLY = ("hebrewbooks.org/home.aspx", "loc.gov/newspapers/index")


def parse(text):
    entries, cur = [], None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = HEAD.match(line)
        if m and not line.startswith("http"):
            title, extra = m["title"].strip(" –-"), m["rest"].strip(" –-")
            # "אונזער וואָרט – יובילעאום־אויסגאַבע", "נײַע פּרעסע [יוביליי נומערן]": the note is not the title
            br = re.search(r"\s*\[([^\]]+)\]\s*$", title)
            if br:
                title, extra = title[:br.start()].strip(), br.group(1)
            elif " – " in title:
                title, extra = title.split(" – ", 1)[0].strip(), title.split(" – ", 1)[1].strip()
            place = (m["place"] or "").strip()
            cur = {"title": title, "place": PLACE_FIXES.get(place, place), "years": m["years"].replace("–", "-"),
                   "extra": extra, "url": "", "coverage": "", "notes": [], "other_titles": []}
            entries.append(cur)
        elif line.startswith("http") and cur is not None and not cur["url"]:
            cur["url"] = line
        elif cur is not None and line.startswith("["):
            cur["coverage"] = line.strip("[] ")
            cur["other_titles"] += ALT_QUOTED.findall(line)
        elif cur is not None and line.startswith("("):
            cur["notes"].append(line.strip("() "))
            cur["other_titles"] += [t.strip() for t in ALT_LATIN.findall(line)] + ALT_QUOTED.findall(line)
    keep = [e for e in entries if e["url"] and not any(c in e["url"] for c in COLLECTION_ONLY)]
    for e in keep:
        if e["extra"] and not e["coverage"]:
            e["coverage"] = e["extra"]          # "– נומ' 1", "[יוביליי נומערן]"
        e.pop("extra")
    return keep, [e for e in entries if e not in keep]


def main(src, date):
    keep, dropped = parse(Path(src).read_text("utf-8"))
    OUT.write_text(json.dumps({"date": date, "compiler": "Eliezer Niborski", "entries": keep},
                              ensure_ascii=False, indent=1), "utf-8")
    print(f"{len(keep)} periodical links -> {OUT}; left out (collection-level links): "
          + ", ".join(e["title"] for e in dropped))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
