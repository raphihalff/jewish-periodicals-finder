"""Otzar HaHochma (otzar.org): ~160,000 scanned Hebrew books and periodical
volumes. Searching the catalog is free; reading the scans needs a
subscription (Brandeis has one), so hits are reported as RESTRICTED.

The catalog comes from the same public endpoints Otzar's web reader
(tablet.otzar.org) uses: `api/books/info` lists every volume (id, title,
volume label, author) and `api/books/{id}` gives a volume's place, Hebrew-
calendar years, variant titles and authors. The list is fetched once and
searched locally; details are fetched only for the few candidate titles.

Titles are in Hebrew script only, so a query needs its original-script
title (or a Hebrew `title`) to find anything here.
"""

import json
import re
import threading
import time

from rapidfuzz import fuzz, process

from ..diskindex import open_index, reader
from ..http import PROJECT_ROOT, _session, fetch
from ..models import DigitalStatus, Hit, Query
from ..normalize import clean, is_hebrew_script, normalize_title
from .base import Connector, file_date

BASE = "https://tablet.otzar.org"
CACHE_FILE = PROJECT_ROOT / "cache" / "otzar_books.json"
DB_FILE = PROJECT_ROOT / "cache" / "otzar_books.sqlite"     # built from CACHE_FILE (diskindex)
MAX_AGE_DAYS = 30
MIN_CANDIDATE_SCORE = 75   # loose prefilter; the matcher makes the real call
MAX_TITLES = 4             # title/author groups per query to fetch details for

_GEMATRIA = dict(zip("אבגדהוזחטיכלמנסעפצקרשתךםןףץ",
                     [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 200, 300, 400,
                      20, 40, 50, 80, 90]))


# Otzar's placeholders: חש"ד = no printing date, חמ"ד = no printing place
NO_DATE = {"חשד", "בלאשנה"}
NO_PLACE = {"חמד", "בלאמקום"}


def _key(s):
    return re.sub(r"[\"'״׳\s]", "", s or "")


def hebrew_year(s):
    """'תרס"ט' -> 1909 (the Gregorian year in which most of 5669 falls).
    Years are written without the thousands, so 5000 is assumed."""
    if _key(s) in NO_DATE:
        return None
    n = sum(_GEMATRIA.get(ch, 0) for ch in s or "")
    if not 1 <= n < 1000:
        return None
    return 5000 + n - 3760


def _year_name(lst):
    return clean(lst[0]["name"]) if lst else ""


class OtzarHaHochma(Connector):
    def snapshot(self):
        d = file_date(CACHE_FILE)
        return ("Otzar HaHochma title list", d) if d else None

    id = "otzar"
    name = "Otzar HaHochma"
    kind = "digital"
    homepage = "https://www.otzar.org"

    def __init__(self):
        self._keys = None           # normalized titles, for matching; volumes stay on disk (DB_FILE)
        self._lock = threading.Lock()

    # ------------------------------------------------------------ index

    def _refresh_list(self):
        """Fetch a new title list when ours is over MAX_AGE_DAYS old (Otzar refuses this since
        Nov. 2026: then the last copy is kept, with its date, and not retried or worked around)."""
        if CACHE_FILE.exists() and time.time() - CACHE_FILE.stat().st_mtime < MAX_AGE_DAYS * 86400:
            return
        r = _session.get(f"{BASE}/api/books/info", timeout=(30, 900))
        if r.status_code in (401, 403) and CACHE_FILE.exists():
            return                  # touching the file would hide its real date, so it is left as it is
        r.raise_for_status()
        books = [[b["id"], clean(b.get("name") or ""), clean(b.get("volume") or ""), clean(b.get("author") or "")]
                 for b in r.json() if not b.get("inSystemDeleted") and b.get("name")]
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(books, ensure_ascii=False), "utf-8")

    @staticmethod
    def _build(c, src):
        c.execute("create table books (key text, id integer, name text, volume text, author text)")
        c.executemany("insert into books values (?,?,?,?,?)",
                      ((normalize_title(b[1]), *b) for b in json.loads(src.read_text("utf-8"))))
        c.execute("delete from books where key = ''")
        c.execute("create index books_key on books (key)")

    def _load(self):
        """The normalized titles to match against (about 10 MB, where the whole list took ~90 MB)."""
        with self._lock:
            if self._keys is None:
                self._refresh_list()
                self._db = open_index(CACHE_FILE, DB_FILE, self._build)
                with reader(self._db) as c:
                    self._keys = [k for (k,) in c.execute("select distinct key from books")]
            return self._keys

    def _volumes(self, key):
        """[(id, name, volume, author)] of every volume with this normalized title."""
        with reader(self._db) as c:
            return [tuple(r) for r in c.execute("select id, name, volume, author from books where key = ? order by id",
                                                (key,))]

    def details(self, book_id):
        body = fetch(self.id, f"{BASE}/api/books/{book_id}", delay=1.0, max_age_days=90)
        data = json.loads(body)
        d = data[0] if isinstance(data, list) and data else {}
        d.pop("pages", None)
        return d

    # ------------------------------------------------------------ search

    def search(self, query: Query) -> list[Hit]:
        titles = [t for t in query.all_titles() if is_hebrew_script(t)]
        if not titles:
            return []
        keys = self._load()
        found = {}
        for t in titles:
            q = normalize_title(t)
            if not q:
                continue
            for key, score, _ in process.extract(q, keys, scorer=fuzz.token_sort_ratio, limit=MAX_TITLES,
                                                 score_cutoff=MIN_CANDIDATE_SCORE):
                found[key] = max(score, found.get(key, 0))
        # Different publications often share a title (several journals called
        # תלפיות), so volumes are grouped by title + author before scoring.
        groups = []
        for key in sorted(found, key=found.get, reverse=True):
            by_author = {}
            for b in self._volumes(key):
                by_author.setdefault(normalize_title(b[3]), []).append(b)
            groups += sorted(by_author.values(), key=len, reverse=True)
        return [self._title_hit(g) for g in groups[:MAX_TITLES]]

    def _title_hit(self, vols):
        """All volumes sharing one title -> one hit. Place, years and variant
        titles come from the first and last volume's detail records."""
        vols = sorted(vols, key=lambda b: b[0])
        first = self.details(vols[0][0])
        last = self.details(vols[-1][0]) if len(vols) > 1 else first
        years = [y for y in (hebrew_year(_year_name(d.get(k) or [])) for d in (first, last)
                             for k in ("fromyear", "toyear")) if y]
        span = f"{min(years)}-{max(years)}" if years and min(years) != max(years) else (str(years[0]) if years else "")
        heb_dates = " - ".join(dict.fromkeys(x for x in (_year_name(first.get("fromyear") or []),
                                                         _year_name(last.get("toyear") or [])) if x))
        place = clean((first.get("places") or [{}])[0].get("name", ""))
        if _key(place) in NO_PLACE:
            place = ""
        # Untitled-author volumes that merely share a name (many unrelated books
        # called בית יעקב) end up in one group; when its first and last volumes
        # disagree on place or author it is not one publication, so its date
        # span and place say nothing and must not corroborate a match.
        def _place(d):
            p = clean((d.get("places") or [{}])[0].get("name", ""))
            return "" if _key(p) in NO_PLACE else p

        def _authors(d):
            return {clean(a.get("name", "")) for a in d.get("authors") or []}
        mixed = last is not first and (
            (_place(first) and _place(last) and _place(first) != _place(last))
            or (_authors(first) and _authors(last) and not _authors(first) & _authors(last)))
        if mixed:
            place, years = "", []
        addnames = [clean(a.get("name", "")) for a in first.get("addnames") or [] if a.get("name")]
        labels = [b[2] for b in vols if b[2]]
        holdings = f"{len(vols)} volume(s)" + (": " + ", ".join(labels[:30]) + (" ..." if len(labels) > 30 else "")
                                               if labels else "")
        return Hit(
            source=self.id, institution=self.name, title=vols[0][1], title_original=vols[0][1],
            place=place, dates=f"{heb_dates} ({span})" if heb_dates and span else heb_dates,
            years=set(range(min(years), max(years) + 1)) if years else set(),
            holdings=holdings, physical=False, digital=DigitalStatus.RESTRICTED,
            url=f"{BASE}/#/b/{vols[0][0]}", record_id=str(vols[0][0]),
            flags=["subscription_required"] + (["mixed_group"] if mixed else []),
            raw={"volume_ids": [b[0] for b in vols], "author": vols[0][3], "variant_titles": addnames,
                 "authors": [clean(a.get("name", "")) for a in first.get("authors") or []]},
        )
