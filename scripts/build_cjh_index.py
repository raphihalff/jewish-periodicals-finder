"""Build holdings_search/cjh_records.json from the Center for Jewish History's
MARC XML export of its periodicals (sent by CJH on request; new exports when
their catalog changes).

  venv/bin/python scripts/build_cjh_index.py cache/cjh_export/records.periodicals.11202026.xml 2026-11-20

Keeps, per record: Aleph ID (001 -> links.cjh.org/primo/CJH_ALEPH<id>), titles in
both scripts (245 / 880, 246, 130, 222), place, dates, OCLC/ISSN/LCCN, the owning
partner (OWN), location and call number (852), and the volumes held. Partners
record volumes in two ways (CJH's note): some in the bib record's 866, others in
the attached item records, exported as Z30 $d. Both are kept.

Records marked STA SUPPRESSED are left out: CJH hides them from its public
catalog. The output is git-ignored; it is deployed with the app.
"""

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "holdings_search" / "cjh_records.json"
NS = "{http://www.loc.gov/MARC21/slim}"


def subs(df, codes=None):
    return [(s.get("code"), (s.text or "").strip()) for s in df.iterfind(NS + "subfield")
            if (codes is None or s.get("code") in codes) and (s.text or "").strip()]


def text(df, codes):
    return re.sub(r"\s+", " ", " ".join(v for _, v in subs(df, codes))).strip(" /:;,.=")


def link_tag(df):
    """'880' $6 '245-01/(2/r' -> '245'"""
    six = next((v for c, v in subs(df, "6")), "")
    return six[:3]


def volumes(items):
    """Z30 $d values ('Vol. 2/1', 'Vol. 2/2', …) -> one readable, de-duplicated line."""
    seen = list(dict.fromkeys(v for v in items if v))
    return "; ".join(seen)


def record(el):
    f = [df for df in el if df.get("tag")]
    by = lambda t: [df for df in f if df.get("tag") == t]
    ctl = {df.get("tag"): (df.text or "") for df in el.iterfind(NS + "controlfield")}
    if any(text(df, "a").upper() == "SUPPRESSED" for df in by("STA")):
        return None
    title = next((text(df, "abnp") for df in by("245")), "")
    t880 = [df for df in by("880")]
    title_orig = next((text(df, "abnp") for df in t880 if link_tag(df) == "245"), "")
    others = [text(df, "a") for t in ("246", "130", "222") for df in by(t)]
    others += [text(df, "a") for df in t880 if link_tag(df) in ("246", "130", "222")]
    pub = next(iter(by("264") + by("260")), None)
    place = text(pub, "a") if pub is not None else ""
    dates = text(pub, "c") if pub is not None else ""
    d008 = ctl.get("008", "")
    oclc = [re.sub(r"\D", "", v) for df in by("035") for c, v in subs(df, "a") if "OCoLC" in v]
    f852 = next(iter(by("852")), None)
    z30 = by("Z30")
    call = (text(f852, "hi") if f852 is not None else "") or next((text(df, "hi") for df in z30), "")
    return {
        "id": ctl.get("001", ""),
        "title": title, "title_original": title_orig,
        "other_titles": list(dict.fromkeys(t for t in others if t and t != title))[:6],
        "place": place, "dates": dates,
        "date1": d008[7:11] if len(d008) > 11 else "", "date2": d008[11:15] if len(d008) > 15 else "",
        "numbering": "; ".join(text(df, "a") for df in by("362")),
        "oclc": [o for o in dict.fromkeys(oclc) if o],
        "issn": [text(df, "a") for df in by("022") if text(df, "a")],
        "lccn": next((text(df, "a") for df in by("010")), ""),
        "partner": next((text(df, "a") for df in by("OWN")), ""),
        "collection": text(f852, "c") if f852 is not None else "",
        "call_number": call,
        "holdings": "; ".join(text(df, "a") for df in by("866") if text(df, "a")),
        "item_volumes": volumes(v for df in z30 for c, v in subs(df, "d")),
        "serial": (el.findtext(NS + "leader") or "")[7:8] == "s",
    }


def main(src, export_date):
    rows, skipped = [], 0
    for _, el in ET.iterparse(src, events=("end",)):
        if el.tag != NS + "record":
            continue
        r = record(el)
        if r is None:
            skipped += 1
        else:
            rows.append(r)
        el.clear()
    OUT.write_text(json.dumps({"export_date": export_date, "source_file": Path(src).name, "records": rows},
                              ensure_ascii=False), "utf-8")
    print(f"{len(rows)} records -> {OUT} ({skipped} suppressed left out), export of {export_date}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
