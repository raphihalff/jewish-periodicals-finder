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
from array import array
from pathlib import Path

from rapidfuzz import fuzz, process

from ..diskindex import open_index, reader
from ..http import PROJECT_ROOT
from ..models import DigitalStatus, Hit, Query
from ..normalize import extract_years, normalize_title, strip_article
from .primo_classic import PrimoClassic

INDEX = Path(__file__).resolve().parent.parent / "cjh_records.json"
DB_FILE = PROJECT_ROOT / "cache" / "cjh_records.sqlite"     # built from INDEX (diskindex)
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

    @staticmethod
    def _build(c, src):
        data = json.loads(src.read_text("utf-8"))
        c.execute("create table recs (i integer primary key, rec text)")
        c.execute("create table forms (form text, i integer)")
        c.execute("create table ids (kind text, value text, i integer)")
        c.execute("insert into meta values ('export_date', ?)", (data.get("export_date", ""),))
        for i, r in enumerate(data["records"]):
            c.execute("insert into recs values (?, ?)", (i, json.dumps(r, ensure_ascii=False)))
            for t in [r["title"], r["title_original"], *r["other_titles"]]:
                c.executemany("insert into forms values (?, ?)", ((n, i) for n in (_forms(t) if t else [])))
            c.executemany("insert into ids values ('oclc', ?, ?)", ((o, i) for o in r["oclc"]))
            c.executemany("insert into ids values ('issn', ?, ?)", ((x.replace("-", "").upper(), i) for x in r["issn"]))
        c.execute("create index ids_kv on ids (kind, value)")

    def _index(self):
        """Title forms (for matching) and their record numbers; the records themselves stay on disk
        (DB_FILE): ~100 MB in memory as Python objects, a few MB this way."""
        with self._idx_lock:
            if self._idx is None:
                if not INDEX.exists():
                    self._idx = {"date": "", "forms": [], "owner": array("i"), "db": None}
                    return self._idx
                db = open_index(INDEX, DB_FILE, self._build)
                with reader(db) as c:
                    date = (c.execute("select value from meta where key='export_date'").fetchone() or ("",))[0]
                    rows = c.execute("select form, i from forms order by rowid").fetchall()
                self._idx = {"date": date, "forms": [f for f, _ in rows], "owner": array("i", (i for _, i in rows)),
                             "db": db}
            return self._idx

    def _records(self, ids):
        with reader(self._idx["db"]) as c:
            got = dict(c.execute(f"select i, rec from recs where i in ({','.join('?' * len(ids))})", ids))
        return [json.loads(got[i]) for i in ids if i in got]

    def _by_id(self, kind, value):
        with reader(self._idx["db"]) as c:
            return [i for (i,) in c.execute("select i from ids where kind=? and value=? order by rowid", (kind, value))]

    def snapshot(self):
        d = self._index()["date"]
        return ("CJH catalog export", d) if d else None

    def search(self, query: Query) -> list[Hit]:
        idx = self._index()
        if not idx["forms"]:
            return super().search(query)
        found = []
        for kind, v in (("oclc", query.oclc), ("issn", (query.issn or "").replace("-", "").upper())):
            if v:
                found += self._by_id(kind, v)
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
        return [self._from_export(r, idx["date"]) for r in self._records(found)]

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
