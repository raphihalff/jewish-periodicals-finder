"""OSU Union List of Digitized Jewish Historic Newspapers, Periodicals and
e-Journals -- a librarian-curated index of where Jewish periodicals have
been digitized (JPress, HebrewBooks, Compact Memory, HathiTrust, ...).

The list is an Excel workbook published as static HTML pages (a "Latin script"
and a "Hebraic script" tab). Since Nov. 2026 the site asks every visitor to pass a
CAPTCHA, so it is not fetched: the pages are saved from a browser and built into
holdings_search/union_list.json (scripts/build_union_list.py), a dated list. Each
title cell links that title's page at the depository (Compact Memory, Polona,
ePaveldas...), which is where results link.
"""

import json
import threading
from pathlib import Path
from dataclasses import dataclass

from bs4 import BeautifulSoup

from ..models import DigitalStatus, Hit, Query
from ..normalize import clean, extract_years, normalize_title, similarity
from .base import Connector, file_date

CACHE_FILE = Path(__file__).resolve().parent.parent / "union_list.json"
MIN_CANDIDATE_SCORE = 70   # loose prefilter; the matcher makes the real call


@dataclass
class Entry:
    title: str
    place: str
    years: str
    language: str
    depository: str
    subscription_required: bool
    url: str = ""                   # the title's page at the depository, from the list's own link


def parse_sheet(html):
    """One sheetNNN.htm page -> entries. Columns: Title / Place / Years /
    Language / Depository. A trailing '⛔' marks a subscription depository.
    Rows with only the depository cell filled are extra depositories for
    the previous title (merged cells in the source workbook)."""
    entries = []
    for tr in BeautifulSoup(html, "html.parser").find_all("tr"):
        tds = tr.find_all(["td", "th"])
        cells = [clean(td.get_text(" ", strip=True)) for td in tds]
        if len(cells) < 4:
            continue
        filled = [c for c in cells if c]
        if len(filled) == 1 and entries and not any(cells[:3]):
            extra = filled[0]
            if len(extra) > 3:
                prev = entries[-1]
                prev.depository = f"{prev.depository}; {extra.replace('⛔', '').strip()}".strip("; ")
                prev.subscription_required |= "⛔" in extra
            continue
        if len(filled) <= 1:
            continue
        title, place, years, language = cells[:4]
        depo = cells[4] if len(cells) > 4 else ""
        if not title or title.lower() == "title" or (len(title) <= 3 and not place and not years):
            continue
        a = tds[0].find("a", href=True)
        url = a["href"] if a and a["href"].startswith("http") else ""
        entries.append(Entry(title, place, years, language, depo.replace("⛔", "").strip(), "⛔" in depo, url))
    return entries


class UnionList(Connector):
    def snapshot(self):
        if not CACHE_FILE.exists():
            return None
        return ("OSU Union List", json.loads(CACHE_FILE.read_text("utf-8")).get("date") or file_date(CACHE_FILE))

    id = "union_list"
    name = "OSU Union List of Digitized Jewish Periodicals"
    kind = "digital"
    homepage = "https://library.osu.edu/projects/hebrew-lexicon/Jewish-Press.htm"

    def __init__(self):
        self._index = None
        self._lock = threading.Lock()

    def available(self):
        return CACHE_FILE.exists()

    def entries(self):
        return [Entry(**d) for d in json.loads(CACHE_FILE.read_text("utf-8"))["entries"]]

    def index(self):
        # Build fully, then publish: concurrent searches (the web tool's two
        # lanes) must never see a half-built, empty index.
        with self._lock:
            if self._index is None:
                index = {}
                for e in self.entries():
                    index.setdefault(normalize_title(e.title), []).append(e)
                self._index = index
        return self._index

    def search(self, query: Query) -> list[Hit]:
        hits = []
        for t in {normalize_title(x) for x in query.all_titles()} - {""}:
            for key, entries in self.index().items():
                if similarity(t, key) >= MIN_CANDIDATE_SCORE:
                    hits.extend(self._to_hit(e) for e in entries)
        return hits

    # Better addresses than the list's own page, from E. Niborski (Nov. 2026)
    URLS = {"Dorot": "https://jgsny.org/publications/dorot/"}

    def _to_hit(self, e):
        # Each depository listed for a title becomes its own hit.
        return Hit(
            source=self.id, title=e.title, place=e.place, dates=e.years, years=extract_years(e.years),
            institution=e.depository or "unspecified depository",
            digital=DigitalStatus.RESTRICTED if e.subscription_required else DigitalStatus.OPEN,
            url=self.URLS.get(e.title) or e.url or self.homepage,
            raw={"language": e.language},
        )
