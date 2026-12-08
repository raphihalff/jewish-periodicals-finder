"""HathiTrust: which volumes are scanned, and which are full view.

Two ways in:
  * a local index built from the Hathifiles (holdings_search/hathifiles.py)
    -- used whenever cache/hathifiles.sqlite exists: no requests to
    HathiTrust, and titles can be matched too, not only identifiers;
  * otherwise the Bib API (official, free, no key), by OCLC number, ISSN or
    LCCN only. It sits behind Cloudflare, which refuses automated clients
    from many server addresses -- hence the local index on the server.
Each hit says which volumes ('v. 1-2 (1924-1925)') are full view and which
search-only.
"""

import json
import re

from ..hathifiles import Index
from ..http import FetchError, fetch
from ..models import DigitalStatus, Hit, Query
from ..normalize import clean, extract_years, split_title_script
from .base import Connector, file_date

API = "https://catalog.hathitrust.org/api/volumes/brief/{kind}/{value}.json"
FULL_VIEW = "full view"


def _lccn(v):
    """'a 50008017 //r84' -> 'a50008017' (normalized LCCN)."""
    return re.sub(r"\s+", "", re.split(r"//", v or "")[0])


class HathiTrust(Connector):
    id = "hathitrust"
    name = "HathiTrust"
    kind = "digital"
    homepage = "https://www.hathitrust.org"

    MAX_RECORDS = 15

    def snapshot(self):
        # the monthly Hathifiles index when present; otherwise HathiTrust's live API
        index = Index()
        if index.available():
            d = file_date(index.path)
            return ("HathiTrust monthly catalog file", d) if d else None
        return None

    def search(self, query: Query) -> list[Hit]:
        index = Index()
        if index.available():
            return self._search_local(query, index)
        return self._search_api(query)

    def _search_local(self, query, index):
        bibs = index.by_identifier(query.oclc, query.issn, query.lccn)
        for t in query.all_titles():
            if t:
                bibs += index.by_title(t)
        hits = []
        for bib in list(dict.fromkeys(bibs))[: self.MAX_RECORDS]:
            rec = index.record(bib)
            if rec:
                hits.append(self._local_hit(rec, query))
        return hits

    def _local_hit(self, rec, query):
        full, limited = [], []
        for htid, access, desc, date_used in rec["volumes"]:
            label = clean(desc) or (date_used if date_used and date_used != "9999" else "") or "(one volume)"
            (full if access == "allow" else limited).append(label)
        parts = ([f"Full view: {'; '.join(full)}"] if full else []) + \
                ([f"Search-only: {'; '.join(limited)}"] if limited else [])
        q_oclc = re.sub(r"\D", "", query.oclc or "").lstrip("0")
        q_issn, q_lccn = re.sub(r"[^0-9Xx]", "", query.issn or "").upper(), _lccn(query.lccn).lower()
        dates = clean(re.sub(r"^[^,]*,\s*", "", rec["imprint"] or ""))       # "Publisher, 1945-48." -> "1945-48."
        # Hathifiles titles may carry both scripts in one field: "Der farband.,דער פארבאנד."
        main = clean(re.split(r"\s/\s", rec["title"] or "")[0])
        latin, hebrew = split_title_script(main.replace(",", " , "))
        latin, hebrew = latin.strip(" ,."), hebrew.strip(" ,.")
        return Hit(
            source=self.id, institution=self.name, title=latin or main, title_original=hebrew,
            dates=dates, years=extract_years(" ".join(full + limited)) or extract_years(dates),
            holdings=" | ".join(parts), physical=False,
            digital=DigitalStatus.OPEN if full else DigitalStatus.RESTRICTED,
            url=f"https://catalog.hathitrust.org/Record/{rec['bib']}", record_id=rec["bib"],
            record_type="serial" if rec["fmt"] == "SE" else "book",
            oclc=q_oclc if q_oclc and q_oclc in rec["oclc"] else "",
            issn=query.issn.strip() if q_issn and q_issn in rec["issn"] else "",
            lccn=q_lccn if q_lccn and q_lccn in rec["lccn"] else "",
            flags=[] if full else ["search_only"],
            raw={"full_view": full, "search_only": limited, "lang": rec["lang"], "source": "hathifiles"},
        )

    def _search_api(self, query):
        lookups = [("oclc", re.sub(r"\D", "", query.oclc or "")), ("issn", (query.issn or "").strip()),
                   ("lccn", _lccn(query.lccn))]
        records, items = {}, []
        for kind, value in lookups:
            if not value:
                continue
            try:
                data = json.loads(fetch(self.id, API.format(kind=kind, value=value), delay=1.0, max_age_days=30))
            except FetchError as e:
                if e.status == 404:
                    continue
                raise
            records.update(data.get("records") or {})
            items += data.get("items") or []
        return [self._hit(rid, rec, [i for i in items if i.get("fromRecord") == rid], query)
                for rid, rec in records.items()]

    def _hit(self, rid, rec, items, query):
        seen, full, limited = set(), [], []
        for i in items:
            key = (i.get("htid"), i.get("enumcron"))
            if key in seen:
                continue
            seen.add(key)
            label = clean(str(i.get("enumcron") or "")) or "(one volume)"
            (full if FULL_VIEW in (i.get("usRightsString") or "").lower() else limited).append(label)
        parts = []
        if full:
            parts.append(f"Full view: {'; '.join(full)}")
        if limited:
            parts.append(f"Search-only: {'; '.join(limited)}")
        oclcs = rec.get("oclcs") or []
        q_oclc = re.sub(r"\D", "", query.oclc or "")
        dates = "; ".join(rec.get("publishDates") or [])
        return Hit(
            source=self.id, institution=self.name, title=clean((rec.get("titles") or [""])[0]),
            dates=dates, years=extract_years(" ".join(full + limited)) or extract_years(dates),
            holdings=" | ".join(parts), physical=False,
            digital=DigitalStatus.OPEN if full else DigitalStatus.RESTRICTED,
            url=rec.get("recordURL", ""), record_id=rid,
            oclc=q_oclc if q_oclc in oclcs else (oclcs[0] if oclcs else ""),
            issn=(query.issn or "").strip() if query.issn and query.issn.strip() in (rec.get("issns") or []) else "",
            lccn=_lccn(query.lccn) if _lccn(query.lccn) in [_lccn(x) for x in rec.get("lccns") or []] else "",
            flags=[] if full else ["search_only"],
            raw={"full_view": full, "search_only": limited, "lccns": rec.get("lccns"), "issns": rec.get("issns")},
        )
