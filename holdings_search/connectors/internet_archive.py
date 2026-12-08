"""Internet Archive via its advanced-search API (official, free, no key).
https://archive.org/advancedsearch.php

Searches text items by title phrase, in both scripts. Periodicals are
usually uploaded one issue per item ('Nir, 1970', 'Die Zukunft, 18. April,
Jahrg. XVI ...'), so items are grouped by base title + collection into one
hit per run. Items only in IA's lending library ("inlibrary",
"printdisabled") are borrowable, not open, and reported as RESTRICTED.
"""

import json
import re

from ..http import fetch
from ..models import DigitalStatus, Hit, Query
from ..normalize import clean, extract_years, normalize_title, title_variants
from .base import Connector

API = "https://archive.org/advancedsearch.php"
FIELDS = ["identifier", "title", "date", "year", "publisher", "language", "collection", "volume", "issue"]
LENDING = {"inlibrary", "printdisabled", "lendinglibrary", "internetarchivebooks"}
ROWS = 100
MAX_GROUPS = 4


def base_title(title):
    """'Nir, 1970' / 'Die Zukunft, 18. April, Jahrg. XVI, Bd. 63' -> the
    journal name: cut at the first ', <digit>', ' - ', ' / ', or a volume /
    issue marker."""
    t = clean(title if isinstance(title, str) else " ".join(title or []))
    t = re.split(r",?\s+(?=\d)|\s+[-/]\s+|,?\s+\b(?:vol|v|no|nr|jahrg|bd|heft|issue)\b\.?\s*\d", t, flags=re.I)[0]
    return t.strip(" ,.:;")


def _place(publisher):
    """'New York : Yeshiva College' -> 'New York'; without the ' : ' the
    field is just a publisher name, so no place."""
    p = clean(str((_list(publisher) or [""])[0]))
    return p.split(":")[0].strip(" [],") if ":" in p else ""


def _list(v):
    return v if isinstance(v, list) else [v] if v else []


class InternetArchive(Connector):
    id = "internet_archive"
    name = "Internet Archive"
    kind = "digital"
    homepage = "https://archive.org"

    def search(self, query: Query) -> list[Hit]:
        docs = {}
        for v in title_variants(*query.all_titles()):
            if len(v) < 3:
                continue
            q = f'title:("{v}") AND mediatype:texts'
            data = json.loads(fetch(self.id, API, {"q": q, "fl[]": FIELDS, "rows": str(ROWS), "output": "json"},
                                    delay=1.0, max_age_days=30))
            for d in (data.get("response") or {}).get("docs", []):
                docs.setdefault(d["identifier"], d)
        groups = {}
        for d in docs.values():
            colls = _list(d.get("collection"))
            main = next((c for c in colls if c not in LENDING and not c.startswith("fav-")), colls[0] if colls else "")
            key = (normalize_title(base_title(d.get("title", ""))), main)
            groups.setdefault(key, []).append(d)
        ranked = sorted(groups.items(), key=lambda kv: len(kv[1]), reverse=True)[:MAX_GROUPS * 3]
        return [self._hit(coll, items) for (_, coll), items in ranked]

    def _hit(self, coll, items):
        items = sorted(items, key=lambda d: str(d.get("date") or d.get("year") or ""))
        years = set()
        for d in items:
            years |= extract_years(str(d.get("year") or d.get("date") or "")[:4])
        span = f"{min(years)}-{max(years)}" if len(years) > 1 else (str(min(years)) if years else "")
        lending = all(set(_list(d.get("collection"))) & LENDING for d in items)
        title = base_title(items[0].get("title", ""))
        return Hit(
            source=self.id, institution=self.name, title=title, title_original=title,
            place=_place(items[0].get("publisher")),
            dates=span, years=years, holdings=f"{len(items)} item(s)" + (f" in '{coll}'" if coll else ""),
            physical=False, digital=DigitalStatus.RESTRICTED if lending else DigitalStatus.OPEN,
            url=f"https://archive.org/details/{items[0]['identifier']}" if len(items) == 1 else
                "https://archive.org/search?query=" + re.sub(r"\s+", "+", f'title:("{title}")'),
            record_id=items[0]["identifier"], flags=["lending_library"] if lending else [],
            raw={"identifiers": [d["identifier"] for d in items[:100]], "collection": coll},
        )
