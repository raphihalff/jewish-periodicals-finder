"""The Sharing is Caring Archive (archive.yiddish.nu): articles from Yiddish,
Hebrew and Jewish periodicals, scanned and free to read.

The archive holds single articles, not runs, so a hit says how many articles
of the periodical it has and from which issues ("v.4 no.5 (1905); v.25 no.5
(1920)"), linking to the archive's search for that periodical (or to the item
when there is only one). Matched against a list read from the archive's
"Source" fields (scripts/build_archive_yiddish.py ->
holdings_search/archive_yiddish.json); results carry its date.
"""

import json
import re
import threading
from pathlib import Path
from urllib.parse import urlencode

from ..models import DigitalStatus, Hit, Query
from ..normalize import is_hebrew_script, normalize_title, similarity, strip_article
from .base import Connector

INDEX = Path(__file__).resolve().parent.parent / "archive_yiddish.json"
SITE = "https://archive.yiddish.nu"
MIN_CANDIDATE = 80
YEAR = re.compile(r"(?<!\d)(1[6-9]\d\d|20\d\d)(?!\d)")


class ArchiveYiddish(Connector):
    id = "archive_yiddish"
    name = "Sharing is Caring Archive"
    kind = "digital"
    homepage = SITE

    def __init__(self):
        self._data, self._lock = None, threading.Lock()

    def available(self):
        return INDEX.exists()

    def _load(self):
        with self._lock:
            if self._data is None:
                d = json.loads(INDEX.read_text("utf-8"))
                for p in d["periodicals"]:
                    p["_form"] = strip_article(normalize_title(p["title"]))
                self._data = d
            return self._data

    def snapshot(self):
        return ("Sharing is Caring Archive list", self._load()["date"])

    def search(self, query: Query) -> list[Hit]:
        wanted = [f for f in (strip_article(normalize_title(t)) for t in query.all_titles() if t) if f]
        hits = []
        for p in self._load()["periodicals"]:
            best = max((similarity(q, p["_form"]) for q in wanted
                        if is_hebrew_script(q) == is_hebrew_script(p["_form"])), default=0)
            if best >= MIN_CANDIDATE:
                hits.append(self._hit(p))
        return hits

    def _hit(self, p):
        arts = p["articles"]
        years = {int(y) for a in arts for y in YEAR.findall(a["issue"])}
        issues = list(dict.fromkeys(a["issue"] for a in arts if a["issue"]))
        n = len(arts)
        if n == 1:
            url = f"{SITE}/items/show/{arts[0]['item']}"
        else:
            url = f"{SITE}/items/browse?" + urlencode({"advanced[0][element_id]": 48, "advanced[0][type]": "contains",
                                                       "advanced[0][terms]": p["title"]})
        return Hit(
            source=self.id, institution=self.name, title=p["title"],
            title_original=p["title"] if is_hebrew_script(p["title"]) else "",
            # the articles' years are not the periodical's run: no dates or start year for the matcher
            dates="", years=years, location=self.name, place=p.get("place", ""),
            holdings=f"{n} article{'s' if n > 1 else ''}: " + "; ".join(issues),
            physical=False, digital=DigitalStatus.OPEN, url=url, record_id=f"archive_yiddish:{p['title']}",
            record_type="periodical", flags=["articles_only"],
            raw={"items": [a["item"] for a in arts], "article_years": p["years"]})
