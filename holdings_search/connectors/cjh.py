"""Center for Jewish History: its own catalog export first, the live catalog second.

CJH sent a full MARC XML export of its periodicals (scripts/build_cjh_index.py
-> holdings_search/cjh_records.json), with each partner's volumes, from the
866 field or the item records. Titles are matched against it locally: no
request reaches CJH, and the volumes held can be shown. Only when the export
has nothing close (a title catalogued after the export date) does the
connector fall back to the live guest search CJH's website uses, which CJH
has approved.

Every hit from the export carries the export date (raw["as_of"]), shown in the
results as "CJH catalog export, <date>".

CJH moves from Aleph to Alma within a year (said 2026-11): record IDs and the
live interface will change then.
"""

import json
import re
import threading
from pathlib import Path

from rapidfuzz import fuzz, process

from ..models import DigitalStatus, Hit, Query
from ..normalize import extract_years, normalize_title, strip_article
from .primo_classic import PrimoClassic

INDEX = Path(__file__).resolve().parent.parent / "cjh_records.json"
CANDIDATE = 75            # loose prefilter; the matcher makes the real call
MAX_RECORDS = 25          # names like Tsukunft recur: 17 records in the export

# OWN codes -> institution (sublibraries of one partner share its name)
OWNERS = {"YIVOL": "YIVO Institute for Jewish Research", "YIPER": "YIVO Institute for Jewish Research",
          "LBISE": "Leo Baeck Institute", "LBIBO": "Leo Baeck Institute", "LBIOR": "Leo Baeck Institute",
          "LBILD": "Leo Baeck Institute", "AJHS": "American Jewish Historical Society",
          "ASF": "American Sephardi Federation", "YUM": "Yeshiva University Museum",
          "CGI": "Center for Jewish History", "CJHRR": "Center for Jewish History"}


def _forms(t):
    """'Di Tsukunft (New York, NY) : The Zukunft' -> its full form, the form without the
    bracketed qualifier, and the main title alone ('tsukunft')."""
    out = []
    for v in (t, re.sub(r"\s*\([^)]*\)", "", t), re.split(r"\s+[:=/]\s+|\s*\(", t)[0]):
        n = strip_article(normalize_title(v)) if v else ""
        if n and n not in out:
            out.append(n)
    return out


class CJH(PrimoClassic):
    """PrimoClassic (live) with the CJH export as the first port of call."""

    hybrid = True        # export first, live only when the export has nothing

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._idx, self._idx_lock = None, threading.Lock()

    def _index(self):
        with self._idx_lock:
            if self._idx is None:
                data = json.loads(INDEX.read_text("utf-8")) if INDEX.exists() else {"records": []}
                recs = data["records"]
                forms, owner = [], []
                for i, r in enumerate(recs):
                    for t in [r["title"], r["title_original"], *r["other_titles"]]:
                        for n in (_forms(t) if t else []):
                            forms.append(n)
                            owner.append(i)
                by_id = {}
                for i, r in enumerate(recs):
                    for o in r["oclc"]:
                        by_id.setdefault(("oclc", o), []).append(i)
                    for s in r["issn"]:
                        by_id.setdefault(("issn", s.replace("-", "").upper()), []).append(i)
                self._idx = {"date": data.get("export_date", ""), "recs": recs, "forms": forms,
                             "owner": owner, "by_id": by_id}
            return self._idx

    def snapshot(self):
        d = self._index()["date"]
        return ("CJH catalog export", d) if d else None

    def search(self, query: Query) -> list[Hit]:
        idx = self._index()
        if not idx["recs"]:
            return super().search(query)
        found = []
        for kind, v in (("oclc", query.oclc), ("issn", (query.issn or "").replace("-", "").upper())):
            if v:
                found += idx["by_id"].get((kind, v), [])
        if not found:
            for t in query.all_titles():
                q = strip_article(normalize_title(t)) if t else ""
                if not q:
                    continue
                for _, score, j in process.extract(q, idx["forms"], scorer=fuzz.ratio, limit=MAX_RECORDS * 2,
                                                   score_cutoff=CANDIDATE):
                    found.append(idx["owner"][j])
                # the export gives the bare title; catalogs searched with a subtitle still match its start
                found += [idx["owner"][j] for j, f in enumerate(idx["forms"])
                          if len(f) > 3 and (q + " ").startswith(f + " ")][:MAX_RECORDS]
        found = list(dict.fromkeys(found))[:MAX_RECORDS]
        if not found:
            return super().search(query)          # catalogued after the export, or spelled very differently
        return [self._from_export(idx["recs"][i], idx["date"]) for i in found]

    def _from_export(self, r, date):
        vols = r["holdings"] or r["item_volumes"]
        return Hit(
            source=self.id, institution=OWNERS.get(r["partner"], self.name),
            title=r["title"], title_original=r["title_original"], place=r["place"], dates=r["dates"],
            years=extract_years(vols), location=OWNERS.get(r["partner"], self.name),
            call_number=r["call_number"], holdings=vols, physical=True, digital=DigitalStatus.NOT_DIGITAL,
            oclc=(r["oclc"] or [""])[0], issn=(r["issn"] or [""])[0], lccn=r["lccn"],
            record_id=f"CJH_ALEPH{r['id']}", record_type="serial" if r["serial"] else "monograph",
            url=self.permalink.format(id=f"CJH_ALEPH{r['id']}") if self.permalink else "",
            flags=[] if vols else ["no_inventory_listed"],
            raw={"partner": r["partner"], "pub_start": r["date1"] if r["date1"].isdigit() else "",
                 "as_of": date, "data": "CJH catalog export", "lccn": r["lccn"], "addtitle": r["other_titles"]})
