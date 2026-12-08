"""Library of Congress, Chronicling America: digitized Yiddish and Hebrew
newspapers (Yidishes tageblat, Morgn-zhurnal, Tog, the Providence Izraelit…),
free to read online.

Matched against a title list fetched from the loc.gov API
(scripts/build_loc_newspapers.py -> holdings_search/loc_newspapers.json); the API
sits behind a Cloudflare check, so it is not queried live. LOC's print holdings
are a separate source (the Library of Congress catalog, by Z39.50).
"""

import json
import re
import threading
from pathlib import Path

from ..models import DigitalStatus, Hit, Query
from ..normalize import is_hebrew_script, normalize_title, similarity, strip_article
from .base import Connector

INDEX = Path(__file__).resolve().parent.parent / "loc_newspapers.json"
MIN_CANDIDATE = 75


class LOCNewspapers(Connector):
    id = "loc_newspapers"
    name = "Library of Congress (Chronicling America)"
    kind = "digital"
    homepage = "https://www.loc.gov/collections/chronicling-america/"

    def __init__(self):
        self._data, self._lock = None, threading.Lock()

    def available(self):
        return INDEX.exists()

    def _load(self):
        with self._lock:
            if self._data is None:
                d = json.loads(INDEX.read_text("utf-8"))
                for t in d["titles"]:
                    t["_forms"] = [f for f in (strip_article(normalize_title(x)) for x in
                                               [t["title"], *t["other_titles"], *t["title_hebrew"]]) if f]
                self._data = d
            return self._data

    def snapshot(self):
        return ("Library of Congress newspaper list", self._load()["date"])

    def search(self, query: Query) -> list[Hit]:
        wanted = [f for f in (strip_article(normalize_title(t)) for t in query.all_titles() if t) if f]
        out = []
        for t in self._load()["titles"]:
            best = max((similarity(q, f) for q in wanted for f in t["_forms"]
                        if is_hebrew_script(q) == is_hebrew_script(f)), default=0)
            if best >= MIN_CANDIDATE:
                ys = [int(y) for y in re.findall(r"1[5-9]\d\d|20\d\d", t["years"])]
                years = set(range(min(ys), max(ys) + 1)) if len(ys) >= 2 else set(ys)
                out.append(Hit(
                    source=self.id, institution=self.name, title=t["title"],
                    title_original=(t["title_hebrew"] or [""])[0], place=t["place"], dates=t["years"], years=years,
                    location="Library of Congress", holdings=f"{t['issues']:,} issues, {t['years']}",
                    physical=False, digital=DigitalStatus.OPEN, url=t["url"], record_id=t["url"],
                    record_type="newspaper",
                    raw={"pub_start": min(years) if years else "", "addtitle": t["other_titles"]}))
        return out
