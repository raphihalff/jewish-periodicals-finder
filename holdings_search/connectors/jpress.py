"""NLI Historical Jewish Press (JPress): scans of ~2,400 Jewish newspapers and periodicals (about half open to all;
the rest, marked with a lock, readable only at NLI).

Neither the NLI Search API nor the NLI catalog reliably points to these
scans (ha-ʻEt, Lemberg 1907: the API returns only the microfilm record,
"in library only"), and the newspaper site is behind a human-verification
check. So titles are matched against a local index built from NLI's title
list (scripts/build_jpress_index.py -> holdings_search/jpress_titles.json).
The list gives only a country, not a city. A country can't confirm a city,
but it can rule one out: when the query's place is a known city in another
country (New York vs. Moscow's Eynikayt, listed under Russia), the country is
reported as the hit's place, which the matcher counts as a mismatch.

JPress titles are short ("העת", "Берега - ברגע"): each " - " part is tried as
a title form, and the matcher's start-of-title and year rules decide.
"""

import json
import re
import threading
from pathlib import Path

from ..models import DigitalStatus, Hit, Query
from ..normalize import is_hebrew_script, normalize_place, normalize_title, similarity
from .base import Connector, file_date

INDEX = Path(__file__).resolve().parent.parent / "jpress_titles.json"
URL = "https://www.nli.org.il/he/newspapers/{slug}"
MIN_CANDIDATE = 70          # loose prefilter; the matcher makes the real call
MAX_HITS = 6

# JPress country names (Hebrew) -> English
COUNTRIES = {"ישראל": "Israel", "ארץ ישראל המנדטורית": "Mandatory Palestine", "ארץ ישראל העות'מאנית": "Ottoman Palestine",
             "פולין": "Poland", "ארצות הברית": "United States", "ליטא": "Lithuania", "אוקראינה": "Ukraine",
             "בלארוס": "Belarus", "לטביה": "Latvia", "סרביה": "Serbia", "אוסטרליה": "Australia", "אנגליה": "England",
             "ארגנטינה": "Argentina", "רוסיה": "Russia", "מרוקו": "Morocco", "מצרים": "Egypt", "צרפת": "France",
             "דרום אפריקה": "South Africa", "הונגריה": "Hungary", "קרואטיה": "Croatia", "רומניה": "Romania",
             "גרמניה": "Germany", "תוניסיה": "Tunisia", "מקסיקו": "Mexico", "אוסטריה": "Austria", "הודו": "India",
             "טורקיה": "Turkey", "קנדה": "Canada", "ברזיל": "Brazil", "יוון": "Greece", "מולדובה": "Moldova"}
# canonical city (normalize_place) -> countries JPress may list it under (borders moved)
PALESTINE = {"Israel", "Mandatory Palestine", "Ottoman Palestine"}
CITY_COUNTRIES = {
    "new york": {"United States"}, "chicago": {"United States"}, "philadelphia": {"United States"},
    "boston": {"United States"}, "montreal": {"Canada"}, "buenos aires": {"Argentina"}, "london": {"England"},
    "paris": {"France"}, "berlin": {"Germany"}, "frankfurt": {"Germany"}, "vienna": {"Austria"},
    "moscow": {"Russia"}, "warsaw": {"Poland"}, "krakow": {"Poland", "Austria"}, "piotrkow": {"Poland"},
    "vilnius": {"Lithuania", "Poland", "Russia"}, "lviv": {"Ukraine", "Poland", "Austria"},
    "odessa": {"Ukraine", "Russia"}, "berdychiv": {"Ukraine", "Russia"}, "lyck": {"Germany", "Poland"},
    "jerusalem": PALESTINE, "tel aviv": PALESTINE, "bnei brak": PALESTINE,
}


def _forms(title):
    """'Берега - ברגע' -> ['Берега - ברגע', 'Берега', 'ברגע']"""
    parts = [p.strip() for p in re.split(r"\s+[-–]\s+|^\s*[-–]\s*|\s*[-–]\s*$", title) if p and p.strip()]
    return list(dict.fromkeys([title] + parts))


class JPress(Connector):
    id = "jpress"
    name = "NLI Historical Jewish Press (JPress)"
    kind = "digital"
    homepage = "https://www.nli.org.il/he/newspapers/titles"

    def __init__(self):
        self._entries, self._lock = None, threading.Lock()

    def available(self):
        return INDEX.exists()

    def snapshot(self):
        d = file_date(INDEX)
        return ("NLI title list", d) if d else None

    def _load(self):
        with self._lock:
            if self._entries is None:
                rows = json.loads(INDEX.read_text("utf-8"))
                self._entries = [(r, [(f, normalize_title(f)) for f in _forms(r["title"])]) for r in rows]
            return self._entries

    def search(self, query: Query) -> list[Hit]:
        wanted = [(is_hebrew_script(t), normalize_title(t)) for t in query.all_titles() if t]
        scored = []
        for r, forms in self._load():
            best, best_form = 0, ""
            for f, nf in forms:
                if not nf:
                    continue
                for heb, q in wanted:
                    if heb != is_hebrew_script(f):
                        continue
                    s = similarity(q, nf)
                    if (q + " ").startswith(nf + " "):      # JPress gives the bare title
                        s = max(s, 90)
                    if s > best:
                        best, best_form = s, f
            if best >= MIN_CANDIDATE:
                scored.append((best, r, best_form))
        scored.sort(key=lambda x: -x[0])
        city = normalize_place(query.place)
        return [self._hit(r, form, city) for _, r, form in scored[:MAX_HITS]]

    def _hit(self, r, form, city=""):
        start, end = r["from"][:4], r["to"][:4]
        years = set(range(int(start), int(end) + 1)) if start.isdigit() and end.isdigit() and int(end) - int(start) < 200 else set()
        dates = f"{r['from']} – {r['to']}" if r["from"] else ""
        # The title list gives only the first and last issue: say so, since runs can be sparse
        # (Shabeś zshurnal: 11 issues between 1906 and 1909).
        coverage = f"first issue {r['from']}, last {r['to']} (not necessarily complete)" if r["from"] else ""
        heb = is_hebrew_script(form)
        country = COUNTRIES.get(r.get("country", ""))
        place = country if country and city in CITY_COUNTRIES and country not in CITY_COUNTRIES[city] else ""
        return Hit(
            source=self.id, institution=self.name,
            # the title form that matched (either script); the list's full title is in raw
            title=form, title_original=form if heb else "", place=place,
            dates=dates, years=years, holdings=coverage, physical=False,
            digital=DigitalStatus.OPEN if r.get("open", True) else DigitalStatus.ONSITE_ONLY,
            url=URL.format(slug=r["slug"]), record_id=r["slug"], record_type="newspaper",
            raw={"jpress_title": r["title"], "language": r["language"], "country": r.get("country", ""),
                 "pub_start": start},
        )
