"""WorldCat via parse.bot's third-party WorldCat scraper API.
https://parse.bot/marketplace/c636d925-f1fb-47b8-8c9d-a10b6636d054/worldcat-org-api

FLAGGED: this is not OCLC's official API -- parse.bot scrapes
worldcat.org. Results are useful but (a) may conflict with OCLC's terms of
use, (b) can break without notice when worldcat.org changes, and (c) cost
credits (search_items = 2, get_item_holdings = 3; free tier is 200/month,
5 requests/min). Every hit carries the "third_party_scrape" flag so output
can label it. Swap in OCLC's WorldCat Search API if a WSKey becomes
available.

Key: put it in `.parsebot-key` or env HOLDINGS_PARSEBOT_KEY.
"""

import json

from ..http import fetch, get_api_key
from ..models import DigitalStatus, Hit, Query
from ..normalize import clean, extract_years, normalize_title
from .base import Connector

BASE = "https://api.parse.bot/scraper/ae20a0f3-8b30-441c-82ea-4d91b529f5a3/"
FLAG = "third_party_scrape"


def _get(d, *keys, default=""):
    """First present, non-empty key -- the scraper's field names are only
    partly documented, so accept the plausible variants."""
    for k in keys:
        v = d.get(k) if isinstance(d, dict) else None
        if v not in (None, "", []):
            return v
    return default


class WorldCatParseBot(Connector):
    id = "worldcat_parsebot"
    name = "WorldCat (via parse.bot)"
    kind = "both"
    requires_key = "parsebot"
    flags = [FLAG]
    homepage = "https://search.worldcat.org"

    def __init__(self, address="Waltham, MA", country="US", max_libraries=10, search_limit=5):
        self.address = address
        self.country = country
        self.max_libraries = max_libraries
        self.search_limit = search_limit

    def _call(self, endpoint, params, delay=12.5):
        # 12.5 s between live calls keeps us under the free tier's 5 req/min.
        body = fetch(self.id, BASE + endpoint, params,
                     headers={"X-API-Key": get_api_key("parsebot") or ""},
                     delay=delay, max_age_days=90)
        return json.loads(body)

    # ------------------------------------------------------------ search

    def search(self, query: Query) -> list[Hit]:
        """With an OCLC number, go straight to holdings (3 credits).
        Otherwise search first (2 credits) and fetch holdings for the best
        serial-looking candidate (3 more)."""
        oclc = query.oclc
        bib = {}
        if not oclc:
            records = self.search_items(query)
            if not records:
                return []
            bib = records[0]
            oclc = str(_get(bib, "oclcNumber", "oclc_number"))
        if not oclc:
            return []
        return self.holdings(oclc, bib, query)

    def search_items(self, query: Query):
        q = normalize_title(query.title) or normalize_title(query.title_original)
        if not q:
            return []
        params = {"query": q, "limit": self.search_limit}
        if query.is_serial:
            params["itemType"] = "Serial"
        data = self._call("search_items", params)
        records = _get(data, "briefRecords", "data", default=[])
        if isinstance(records, dict):
            records = _get(records, "briefRecords", default=[])
        return records or []

    def holdings(self, oclc, bib=None, query=None):
        # The API pages holdings 10 at a time (limit 1..10, offset from 1), nearest first.
        params = {"oclc_number": oclc, "address": self.address, "limit": min(self.max_libraries, 10), "offset": 1}
        if self.country:
            params["country"] = self.country
        data = self._call("get_item_holdings", params)
        libs = _get(data, "holdings", "libraries", "institutions", "data", default=[])
        if isinstance(libs, dict):
            libs = _get(libs, "holdings", "libraries", "institutions", default=[])
        electronic = bool(_get(data, "item_is_electronic", default=False))
        bib = bib or {}
        title = clean(str(_get(bib, "title", default=(query.title if query else ""))))
        dates = str(_get(bib, "publicationDate", default=""))
        hits = []
        for lib in libs or []:
            addr = _get(lib, "address", default="")
            if isinstance(addr, dict):
                addr = ", ".join(str(v) for v in addr.values() if v)
            dist = _get(lib, "distance", "distance_miles", default=None)
            hits.append(Hit(
                source=self.id, title=title, dates=dates, years=extract_years(dates), oclc=str(oclc),
                institution=str(_get(lib, "institution_name", "institutionName", "name")),
                location=str(addr),
                physical=not electronic,
                digital=DigitalStatus.RESTRICTED if electronic else DigitalStatus.NOT_DIGITAL,
                url=str(_get(lib, "catalog_link", "catalogLink", "worldcat_page",
                             default=f"https://search.worldcat.org/title/{oclc}")),
                distance_miles=float(dist) if isinstance(dist, (int, float, str)) and str(dist).replace(".", "", 1).isdigit() else None,
                record_id=str(_get(lib, "oclc_symbol", "oclcSymbol", "symbol")),
                flags=[FLAG],
                raw=lib if isinstance(lib, dict) else {"value": lib},
            ))
        if not hits:
            hits.append(Hit(source=self.id, title=title, oclc=str(oclc), institution="(no holdings returned)",
                            url=f"https://search.worldcat.org/title/{oclc}", flags=[FLAG, "no_holdings"],
                            raw=data if isinstance(data, dict) else {}))
        return hits
