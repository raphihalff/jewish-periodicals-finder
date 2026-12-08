"""Eliezer Niborski's list of digitized Yiddish periodicals.

Sent by Eliezer Niborski (Nov. 2026); he agreed to their use in the public tool. About 45 periodicals: Copenhagen, London, Paris, Lodz, Warsaw,
Montreal, Havana, Buenos Aires… on Gallica, the Royal Danish Library, SOAS,
Yad Vashem, the University of Florida, NLI and elsewhere
(scripts/build_niborski_list.py -> holdings_search/niborski_titles.json).

Only links to a periodical's own page are here; whole collections his list points
to (Library of Congress newspapers, HebrewBooks…) are on CONNECTOR_CANDIDATES.md.
Results carry the date note "E. Niborski list, <date>".
"""

import json
import re
import threading
from pathlib import Path

from ..models import DigitalStatus, Hit, Query
from ..normalize import is_hebrew_script, normalize_title, places_agree, similarity, strip_article
from .base import Connector
from .iyp import coverage_en, platform

INDEX = Path(__file__).resolve().parent.parent / "niborski_titles.json"
MIN_CANDIDATE = 80
EXTRA_HOSTS = {"digital.soas.ac.uk": "SOAS Digital Collections", "kb.dk": "Royal Danish Library",
               "collections.yadvashem.org": "Yad Vashem", "memorialdelashoah.org": "Mémorial de la Shoah",
               "defendinghistory.com": "Defending History", "loc.gov": "Library of Congress",
               "yiddish-culture.com": "yiddish-culture.com", "jgsny.org": "Jewish Genealogical Society of New York"}


def _years(s):
    ys = [int(y) for y in re.findall(r"1[5-9]\d\d|20\d\d", s or "")]
    return set(range(min(ys), max(ys) + 1)) if ys and max(ys) - min(ys) < 200 else set()


class Niborski(Connector):
    id = "niborski"
    name = "E. Niborski list of digitized Yiddish periodicals"
    kind = "digital"
    homepage = ""

    def __init__(self):
        self._data, self._lock = None, threading.Lock()

    def available(self):
        return INDEX.exists()

    def _load(self):
        with self._lock:
            if self._data is None:
                d = json.loads(INDEX.read_text("utf-8"))
                for e in d["entries"]:
                    e["_forms"] = [f for f in (strip_article(normalize_title(t))
                                               for t in [e["title"], *e.get("other_titles", [])]) if f]
                self._data = d
            return self._data

    def snapshot(self):
        return ("E. Niborski list", self._load()["date"])

    def search(self, query: Query) -> list[Hit]:
        wanted = [f for f in (strip_article(normalize_title(t)) for t in query.all_titles() if t) if f]
        hits = []
        for e in self._load()["entries"]:
            best = max((similarity(q, f) for q in wanted for f in e["_forms"]
                        if is_hebrew_script(q) == is_hebrew_script(f)), default=0)
            if best >= MIN_CANDIDATE:
                hits.append(self._hit(e))
        return hits

    def _hit(self, e):
        host = re.sub(r"^https?://(www\.)?", "", e["url"]).split("/")[0]
        name = next((v for k, v in EXTRA_HOSTS.items() if k in host), None) or platform(host, e["url"])
        notes = "; ".join(e.get("notes", []))
        coverage = coverage_en(e.get("coverage", ""))
        years = _years(e["years"])
        return Hit(
            source=self.id, institution=self.name, title=e["title"], title_original=e["title"] if is_hebrew_script(e["title"]) else "",
            place=e.get("place", ""), dates=e["years"], years=years, location=name,
            holdings="; ".join(x for x in (coverage, notes) if x), physical=False, digital=DigitalStatus.OPEN,
            url=e["url"], record_id=e["url"], record_type="periodical",
            raw={"pub_start": min(years) if years else "", "addtitle": e.get("other_titles", [])})
