"""National Library of Israel Search API (documented, key-based).
https://www.nli.org.il/en/research-and-teach/open-library/search-api

NLI is both a physical library and the largest digital Judaica collection
(including the Historical Jewish Press), so each record becomes a digital
hit when NLI has a scan, otherwise a physical hit in Jerusalem.
"""

import json

from ..http import FetchError, fetch, get_api_key
from ..models import DigitalStatus, Hit, Query
from ..normalize import clean, extract_years, normalize_title
from .base import Connector

API_BASE = "https://api.nli.org.il/openlibrary/search"
GUEST_KEY = "DVQyidFLOAjp12ib92pNJPmflmB5IessOq1CJQDK"  # public key from NLI's docs page
DC = "http://purl.org/dc/elements/1.1/"
NO_RESULTS_MSG = "unsuccessfully to connect with nliWs"


def _dc(rec, field):
    out = []
    for e in rec.get(DC + field, []) or []:
        if isinstance(e, dict):
            v = e.get("@value") or e.get("@id")
            if v:
                out.append(v)
    return out


class NLI(Connector):
    id = "nli"
    name = "National Library of Israel"
    kind = "both"
    homepage = "https://www.nli.org.il"

    def search(self, query: Query) -> list[Hit]:
        # NLI catalogs in Hebrew script, so the original-script title matches
        # far better than a transliteration. Try it first.
        hits = []
        for t in [query.title_original, query.title] + list(query.other_titles or [])[:2]:
            q = normalize_title(t)
            if q:
                hits = self._search_title(q)
                if hits:
                    break
        return hits

    def _search_title(self, q):
        try:
            body = fetch(self.id, API_BASE,
                         {"query": f"title,contains,{q}", "output_format": "json"},
                         secret_params={"api_key": get_api_key("nli") or GUEST_KEY},
                         no_retry_if=NO_RESULTS_MSG)
        except FetchError as e:
            # NLI answers zero-result searches with HTTP 500 + this message.
            if e.status == 500 and NO_RESULTS_MSG in e.body:
                return []
            raise
        return self.parse(body)

    def parse(self, body):
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            return []
        if not isinstance(data, list):
            return []
        hits = []
        for rec in data:
            if not isinstance(rec, dict):
                continue
            rights = "; ".join(_dc(rec, "accessRights")).lower()
            download, thumb, manifest = _dc(rec, "download"), _dc(rec, "thumbnail"), _dc(rec, "relation")
            has_link = bool(download or thumb or manifest)
            if "online_in_library_only" in rights:
                status = DigitalStatus.ONSITE_ONLY
            elif "online_and_api_access" in rights or (has_link and "online" in rights):
                status = DigitalStatus.OPEN
            elif has_link:
                status = DigitalStatus.UNKNOWN
            else:
                status = DigitalStatus.NOT_DIGITAL
            date = (_dc(rec, "date") or _dc(rec, "non_standard_date") or [""])[0]
            types = _dc(rec, "type")
            hits.append(Hit(
                source=self.id, institution=self.name,
                title=clean(" ".join(_dc(rec, "title"))),
                place=clean("; ".join(_dc(rec, "publisher"))),
                dates=date, years=extract_years(date),
                record_type=(types[0] if types else "").lower(),
                record_id=rec.get("@id", "").rsplit("/", 1)[-1],
                physical=status == DigitalStatus.NOT_DIGITAL,
                digital=status,
                url=(download or manifest or [rec.get("@id", "")])[0],
                raw={"access_rights": rights, "page": rec.get("@id", "")},
            ))
        return hits
