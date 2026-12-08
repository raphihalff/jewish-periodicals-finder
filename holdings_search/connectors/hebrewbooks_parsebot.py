"""HebrewBooks.org periodicals via a parse.bot scraper API.
https://parse.bot (scraper 0d939599-df13-4475-919e-73336e15fb58)

HebrewBooks has no public API; its catalog is read through a third-party
scraper. HebrewBooks did not answer a request for an API (Nov. 2026), so the
periodicals list is used in the public tool, as a saved list with its date;
results link to HebrewBooks' own pages. Every hit carries the
"third_party_scrape" flag.

Three endpoints, each 10 credits per call (free tier 200/month, 100 calls/day):
  list_periodical_issues  the site's whole Periodicals (כתבי עת) catalog,
                          ~7,400 issue records; downloaded into
                          holdings_search/hebrewbooks_periodicals.json (shipped
                          with the app) and searched locally. Saved after every call and resumable;
                          until complete, hits carry "partial_index".
  search_books            live title search of all of HebrewBooks (max 200
                          matches; narrowed by year). Only when the
                          connector is built with live=True -- for issues
                          filed outside the Periodicals category.
  get_book                one book's full record (English title/place,
                          external catalog links); for confirming candidates.
Every response is cached for a year, so repeated runs cost nothing.
Key: `.parsebot-key`.
"""

import json
import re
import threading

from rapidfuzz import fuzz, process

from ..http import PROJECT_ROOT, FetchError, fetch, get_api_key
from ..matching import RUN_SLACK, _run_bounds
from ..models import DigitalStatus, Hit, Query
from ..normalize import clean, is_hebrew_script, normalize_title
from .base import Connector, file_date

BASE = "https://api.parse.bot/scraper/0d939599-df13-4475-919e-73336e15fb58/"
from pathlib import Path

CACHE_FILE = Path(__file__).resolve().parent.parent / "hebrewbooks_periodicals.json"
PAGE = 0          # 0 = every entry from offset onward (the scraper fetches the whole catalog per call anyway)
FLAG = "third_party_scrape"
MIN_CANDIDATE_SCORE = 75
MAX_TITLES = 4
NO_PLACE = {'חמ"ד', "חמד", "לא נודע"}     # "no printing place" / "unknown"


def base_title(title):
    """The journal name without issue details: 'אידישע ליכט Vol. 10 No. 1 Adar
    5718', 'יגדיל תורה <סלוצק> - שנה ח' and 'טורי ישורון Teves 5735' all carry
    the issue after the Hebrew name, from the first ' - ', Latin letter or
    digit on. HebrewBooks puts disambiguating places in <...>."""
    t = clean(re.sub(r"<[^>]*>", " ", title or ""))
    if not is_hebrew_script(t):
        return clean(re.split(r"\s+-\s+|\s+\d", t)[0])
    return clean(re.split(r"\s+-\s+|[A-Za-z0-9]", t)[0]).strip(" -,:")


class HebrewBooksParseBot(Connector):
    def snapshot(self):
        if not CACHE_FILE.exists():
            return None
        d = json.loads(CACHE_FILE.read_text("utf-8")).get("date") or file_date(CACHE_FILE)
        return ("HebrewBooks periodicals list", d)

    id = "hebrewbooks"
    name = "HebrewBooks.org"
    kind = "digital"
    requires_key = "parsebot"
    flags = [FLAG]
    homepage = "https://hebrewbooks.org"

    def __init__(self, live=False):
        self.live = live            # allow paid search_books calls when the catalog has no match
        self._index = None
        self._complete = False
        self._lock = threading.Lock()

    # ------------------------------------------------------------ catalog download

    def _call(self, endpoint, params, max_age_days=365):
        body = fetch(self.id, BASE + endpoint, params, headers={"X-API-Key": get_api_key("parsebot") or ""},
                     delay=12.5, max_age_days=max_age_days)
        return json.loads(body)["data"]

    def _store(self):
        if CACHE_FILE.exists():
            store = json.loads(CACHE_FILE.read_text("utf-8"))
            if "issues" in store:
                return store
        return {"total": None, "issues": []}

    def download(self, max_calls=1, fresh=False):
        """Fetch the periodicals catalog (10 credits per call), continuing
        from wherever an earlier, capped download stopped. Returns
        (entries_have, entries_total)."""
        store = {"total": None, "issues": []} if fresh else self._store()
        for _ in range(max_calls):
            if store["total"] is not None and len(store["issues"]) >= store["total"]:
                break
            data = self._call("list_periodical_issues", {"offset": len(store["issues"]), "limit": PAGE},
                              max_age_days=0 if fresh else 365)
            if not data.get("issues"):
                break
            store["total"] = data.get("catalog_total") or data.get("matched_count")
            store["issues"] += data["issues"]
            store["date"] = __import__("datetime").date.today().isoformat()
            CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            CACHE_FILE.write_text(json.dumps(store, ensure_ascii=False), "utf-8")
        self._index = None
        return len(store["issues"]), store["total"]

    def _load(self):
        with self._lock:
            if self._index is None:
                store = self._store()
                self._complete = bool(store["total"]) and len(store["issues"]) >= store["total"]
                index = {}
                for i in store["issues"]:
                    key = normalize_title(base_title(i.get("title", "")))
                    if key:
                        index.setdefault(key, []).append(i)
                self._index = index
            return self._index

    def get_book(self, book_id):
        """Full record of one book (10 credits, cached)."""
        return self._call("get_book", {"book_id": str(book_id)})

    def live_search(self, title, start=None, end=None):
        """search_books, narrowed to the run's years when known (10 credits, cached)."""
        params = {"title": title}
        if start and end:
            params.update(year_from=start - RUN_SLACK, year_to=end + RUN_SLACK)
        data = self._call("search_books", params)
        return data.get("results") or []

    def available(self):
        # the saved list needs no key; live search (paid calls) does
        return CACHE_FILE.exists() if not self.live else super().available()

    # ------------------------------------------------------------ search

    def search(self, query: Query) -> list[Hit]:
        titles = [t for t in query.all_titles() if is_hebrew_script(t)]
        index = self._load()
        if not titles or (not index and not self.live):
            return []
        found = {}
        for t in titles:
            q = normalize_title(t)
            keys = list(index) if index else []
            for key, score, _ in process.extract(q, keys, scorer=fuzz.token_sort_ratio,
                                                 limit=MAX_TITLES, score_cutoff=MIN_CANDIDATE_SCORE):
                found[key] = max(score, found.get(key, 0))
            # Catalog titles are often the bare journal name inside a longer
            # catalog title ('כנסת ישראל' in 'ספר ירחון כנסת ישראל : מוקדש...').
            # Only multi-word names, so 'ישראל' alone doesn't match everything;
            # the matcher still scores the full titles afterwards.
            for key in keys:
                if len(key.split()) >= 2 and f" {key} " in f" {q} " and key not in found:
                    found[key] = MIN_CANDIDATE_SCORE
        groups = []
        for key in sorted(found, key=found.get, reverse=True):
            # same title from different cities = different periodicals
            by_place = {}
            for i in index[key]:
                place = clean(i.get("place") or "")
                by_place.setdefault("" if place in NO_PLACE else place, []).append(i)
            groups += sorted(by_place.items(), key=lambda kv: len(kv[1]), reverse=True)
        if not groups and self.live:
            start, end = _run_bounds(query)
            results = self.live_search(normalize_title(titles[0]), start, end)
            by_title = {}
            for r in results:
                place = clean(r.get("place") or "")
                key = (normalize_title(base_title(r.get("title", ""))), "" if place in NO_PLACE else place)
                by_title.setdefault(key, []).append(r)
            groups = sorted(((k[1], v) for k, v in by_title.items()), key=lambda kv: len(kv[1]), reverse=True)
            return [self._hit(place, issues, live=True) for place, issues in groups[:MAX_TITLES]]
        return [self._hit(place, issues) for place, issues in groups[:MAX_TITLES]]

    def _hit(self, place, issues, live=False):
        issues = sorted(issues, key=lambda i: (i.get("year") or 0, int(i.get("book_id") or 0)))
        years = sorted({i["year"] for i in issues if isinstance(i.get("year"), int)})
        span = f"{years[0]}-{years[-1]}" if len(years) > 1 else (str(years[0]) if years else "")
        title = base_title(issues[0].get("title", ""))
        flags = [FLAG] + (["live_search"] if live else [] if self._complete else ["partial_index"])
        return Hit(
            source=self.id, institution="HebrewBooks.org", title=title, title_original=title,
            place=place, dates=span, years=set(years), holdings=f"{len(issues)} issue(s)",
            physical=False, digital=DigitalStatus.OPEN, url=issues[0].get("url", ""),
            record_id=str(issues[0].get("book_id", "")), flags=flags,
            raw={"book_ids": [i.get("book_id") for i in issues],
                 "issue_titles": [i.get("title") for i in issues[:50]]},
        )


def download_cli():
    """python -m holdings_search.connectors.hebrewbooks_parsebot [max_calls]"""
    import sys
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    try:
        have, total = HebrewBooksParseBot().download(max_calls=n, fresh=True)   # a refresh: today's list
    except FetchError as e:
        print(f"stopped: {e}")
        return
    print(f"HebrewBooks periodical catalog: {have} of {total} entries cached")


if __name__ == "__main__":
    download_cli()
