"""Primo "classic" (primo-explore) catalogs via the same guest REST API the
public search page uses: get a guest JWT, then query /pnxs.

Used for the Center for Jewish History, whose shared catalog covers YIVO,
the Leo Baeck Institute, the American Jewish Historical Society, the
American Sephardi Federation, and Yeshiva University Museum. The record's
`lds01` field and each holding's library code say which partner holds it,
so results are reported per partner rather than just "CJH".

This is a front-end API, not a documented public one: requests are paced
and cached, and heavy public-tool traffic should be cleared with CJH.
"""

import json
import re
import threading
import time

from ..http import FetchError, fetch, _session
from ..models import DigitalStatus, Hit, Query
from ..normalize import clean, extract_years, title_variants
from .base import Connector, merge_hits

TOKEN_TTL = 30 * 60


def _place_term(place):
    """'Nyu Yorḳ', 'ניו יארק' -> 'New York' (the canonical form most records carry, e.g.
    in a uniform title '(New York, N.Y.)'); unknown places pass through as written."""
    from ..normalize import PLACE_ALIASES, normalize_place
    canon = normalize_place(place)
    if canon in set(PLACE_ALIASES.values()):
        return canon.title()
    return (place or "").strip(" [].:,")


class PrimoClassic(Connector):
    kind = "physical"

    def __init__(self, id, name, base, inst, vid, scope, lat=None, lon=None, partners=None,
                 tab="default_tab", max_records=25, permalink=""):
        self.id, self.name = id, name
        self.base = base.rstrip("/")
        self.inst, self.vid, self.scope, self.tab = inst, vid, scope, tab
        self.lat, self.lon = lat, lon
        self.partners = partners or {}     # lds01 / library code -> display name
        self.max_records = max_records
        # stable record link, e.g. "https://links.cjh.org/primo/{id}" (needs a source-record ID, not a dedup ID)
        self.permalink = permalink
        self._token, self._token_time = None, 0
        self._lock = threading.Lock()

    @property
    def api(self):
        return f"{self.base}/primo_library/libweb/webservices/rest"

    def _jwt(self):
        with self._lock:
            if not self._token or time.time() - self._token_time > TOKEN_TTL:
                r = _session.get(f"{self.api}/v1/guestJwt/{self.inst}",
                                 params={"isGuest": "true", "lang": "en_US", "viewId": self.vid}, timeout=20)
                r.raise_for_status()
                self._token, self._token_time = r.text.strip().strip('"'), time.time()
            return self._token

    # ------------------------------------------------------------ search

    def search(self, query: Query) -> list[Hit]:
        ids = []
        if query.oclc:
            ids.append(f"any,contains,{query.oclc}")
        if query.issn:
            ids.append(f"issn,exact,{query.issn}")
        for q in ids:
            hits = self.search_q(q)
            if hits:
                return hits
        variants = title_variants(*query.all_titles())
        batches = []
        # Common titles (YIVO has 20+ "Yugnṭ"s) crowd the right one out of the first
        # results; the place narrows them, as a person searching would ("New York").
        place = _place_term(query.place)
        if place:
            batches += [self.search_q(f"title,contains,{v},AND;any,contains,{place}") for v in variants]
        batches += [self.search_q(f"title,contains,{v}") for v in variants]
        return merge_hits(batches)

    def search_q(self, q):
        params = {"inst": self.inst, "vid": self.vid, "tab": self.tab, "scope": self.scope, "q": q,
                  "lang": "en_US", "limit": str(self.max_records), "offset": "0", "sort": "rank",
                  "pcAvailability": "false", "skipDelivery": "N", "rtaLinks": "true"}
        try:
            body = fetch(self.id, f"{self.api}/primo-explore/v1/pnxs", params,
                         headers={"Authorization": f"Bearer {self._jwt()}"}, delay=1.0, max_age_days=30)
        except FetchError as e:
            if e.status in (401, 403):       # stale token: refresh once
                self._token = None
                body = fetch(self.id, f"{self.api}/primo-explore/v1/pnxs", params,
                             headers={"Authorization": f"Bearer {self._jwt()}"}, delay=1.0,
                             max_age_days=30, use_cache=False)
            else:
                raise
        return self.parse(body)

    # ------------------------------------------------------------ parsing

    def _link(self, record_id, disp):
        """Permanent link when a source-record ID is available. Merged duplicates
        ("dedupmrg…") get new IDs whenever the catalog is re-indexed, so use one of
        the records they merge (listed in lds29) instead."""
        if self.permalink:
            prefix = f"{self.inst}_"
            stable = record_id if record_id.startswith(prefix) else next(
                (x for x in (disp.get("lds29") or []) if str(x).startswith(prefix)), "")
            if stable:
                return self.permalink.format(id=stable)
        return f"{self.base}/primo-explore/fulldisplay?docid={record_id}&vid={self.vid}"

    def parse(self, body):
        data = json.loads(body)
        hits = []
        for doc in data.get("docs", []):
            pnx = doc.get("pnx", {})
            disp, add, ctl = pnx.get("display", {}), pnx.get("addata", {}), pnx.get("control", {})
            one = lambda d, k: clean((d.get(k) or [""])[0])
            publisher = one(disp, "publisher")
            place = publisher.split(":")[0].strip(" [];") if ":" in publisher else ""
            rtype = one(disp, "type")
            record_id = one(ctl, "recordid")
            partner_code = one(disp, "lds01")
            common = dict(
                source=self.id, title=one(disp, "title"), dates=one(disp, "creationdate"),
                place=place, oclc=one(add, "oclcid"), issn=one(add, "issn"), record_id=record_id,
                record_type="serial" if rtype in ("se", "journal", "newspaper") else rtype,
                url=self._link(record_id, disp),
                raw={"partner": partner_code, "lccn": one(add, "lccn"), "addtitle": add.get("addtitle", []),
                     "pub_start": (re.search(r"1[5-9]\d\d|20[0-4]\d", one(disp, "creationdate")) or [""])[0]},
            )
            holdings = (doc.get("delivery") or {}).get("holding") or []
            for h in holdings:
                code = h.get("libraryCode") or partner_code
                inst = self.partners.get(code) or self.partners.get(partner_code) or self.name
                location = " / ".join(x for x in (inst, clean(h.get("subLocation") or "")) if x)
                call = clean(h.get("callNumber") or "").strip("()")
                hits.append(Hit(**common, institution=inst, location=location, call_number=call,
                                physical=True, digital=DigitalStatus.NOT_DIGITAL,
                                years=extract_years(common["dates"]) if rtype != "se" else set()))
            if not holdings:
                inst = self.partners.get(partner_code) or self.name
                hits.append(Hit(**common, institution=inst, physical=True, flags=["no_holdings_data"]))
        return hits
