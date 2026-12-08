"""New York Public Library research collections via NYPL's public discovery
API (the JSON service behind the Research Catalog; no key needed):
https://platform.nypl.org/api/v0.1/discovery/resources

Records carry the romanized title, the Hebrew-script parallel title, place,
start/end year and bib level, with one entry per item (shelf mark, location,
volumes). The same index holds ReCAP partner records from Princeton (pb...),
Columbia (cb...) and Harvard (hb...); those libraries are searched directly,
so only NYPL's own records (b...) are kept. Shared-collection records show up
in other catalogs too -- Harvard's HOLLIS lists NYPL's microfilm of ha-ʻEt
(*ZZ-1645) -- which is why NYPL is worth searching on its own.
"""

import json
import re

from ..http import fetch
from ..models import DigitalStatus, Hit, Query
from ..normalize import clean, extract_years, title_variants
from .base import Connector, merge_hits

API = "https://platform.nypl.org/api/v0.1/discovery/resources"
RECORD = "https://www.nypl.org/research/research-catalog/bib/{id}"
PER_PAGE = 25


def _first(r, k):
    v = r.get(k) or []
    return clean(str(v[0])) if v else ""


def _label(v):
    return clean((v or {}).get("prefLabel", "")) if isinstance(v, dict) else clean(str(v or ""))


class NYPL(Connector):
    id = "nypl"
    name = "New York Public Library"
    kind = "physical"
    homepage = "https://www.nypl.org/research/research-catalog"
    lat, lon = 40.7532, -73.9822          # Stephen A. Schwarzman Building

    def search(self, query: Query) -> list[Hit]:
        for scope, value in (("standard_number", query.oclc), ("standard_number", query.issn)):
            if value:
                hits = self._search(value, scope)
                if hits:
                    return hits
        batches = []
        for v in title_variants(*query.all_titles()):
            if len(v) < 2:
                continue
            if query.is_serial:
                # Common titles (Yugnṭ, Tsukunft) are buried among books that contain the word.
                batches.append(self._search(v, "title", serial=True))
            batches.append(self._search(v, "title"))
        return merge_hits(batches)

    def _search(self, q, scope, serial=False):
        params = {"q": q, "search_scope": scope, "per_page": str(PER_PAGE)}
        if serial:
            params["filters[issuance][0]"] = "urn:biblevel:s"
        data = json.loads(fetch(self.id, API, params, delay=0.5, max_age_days=30))
        hits = []
        for e in data.get("itemListElement", []):
            r = e.get("result") or {}
            bib = (r.get("@id") or "").removeprefix("res:")
            if re.match(r"b\d", bib):               # NYPL's own record, not a ReCAP partner's
                hits.append(self._hit(bib, r))
        return hits

    def _hit(self, bib, r):
        start, end = r.get("dateStartYear"), r.get("dateEndYear")
        dates = f"{start}-{'' if end in (None, 9999) else end}" if start and end != start else str(start or "")
        level = (r.get("issuance") or [{}])[0].get("@id", "")
        items = r.get("items") or []
        enums = [clean(" ".join(it.get("enumerationChronology") or [])) for it in items]
        enums = [x for x in dict.fromkeys(enums) if x]
        shelf = next((_first(it, "shelfMark") for it in items if it.get("shelfMark")), "")
        locs = list(dict.fromkeys(_label((it.get("holdingLocation") or [None])[0]) for it in items))
        formats = {_first(it, "formatLiteral").lower() for it in items}
        holdings = "; ".join(enums[:30]) + (" …" if len(enums) > 30 else "")
        if "microform" in formats:
            holdings = "microfilm" + (f": {holdings}" if holdings else "")
        serial = level.endswith(":s")
        years = set()
        for x in enums:
            years |= extract_years(x)
        if not serial and start:
            years = years or extract_years(str(start))
        return Hit(
            source=self.id, institution=self.name,
            title=_first(r, "title").rstrip(" ."),
            title_original=_first(r, "parallelTitle").replace("‏", "").rstrip(" ."),
            place=_first(r, "placeOfPublication"), dates=dates, years=years,
            location=" / ".join(x for x in locs if x), call_number=shelf, holdings=holdings,
            physical=True, digital=DigitalStatus.NOT_DIGITAL, url=RECORD.format(id=bib), record_id=bib,
            oclc=next((o for o in r.get("idOclc") or [] if str(o).isdigit()), ""),
            issn=_first(r, "idIssn"), lccn=_first(r, "idLccn"),
            record_type="serial" if serial else "monograph" if level.endswith(":m") else "",
            flags=[] if items else ["no_holdings_data"],
            raw={"pub_start": str(start or ""), "items": len(items)},
        )

