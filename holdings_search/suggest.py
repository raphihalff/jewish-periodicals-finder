"""'Did you mean...?' for a one-title search that found nothing anywhere.

Library catalogs look up the exact words of a title, so a typo ("Getsletn")
finds nothing at all -- the matcher's tolerance for spelling never comes into
play. This module proposes close spellings from title lists the tool already
keeps locally:

* Hebrew-script titles: whole-title matches against the Index to Yiddish
  Periodicals, JPress, the OSU Union List and Otzar HaHochma title lists.
* Romanized titles: word-by-word corrections against a vocabulary of
  catalog romanizations (ALA-LC): a local catalog list (data/master/*.csv, if present), JPress's
  Latin-script titles and, where the server has it, HathiTrust's Yiddish and
  Hebrew titles. Romanized spelling varies too much for whole-title lists.

Every list is optional: a missing file just means fewer suggestions.
"""

import csv
import json
import sqlite3
import threading
from pathlib import Path

from rapidfuzz import fuzz, process

from .normalize import is_hebrew_script, normalize_title

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
TITLE_CUTOFF = 85        # whole Hebrew-script titles
WORD_CUTOFF = 80         # single romanized words
MAX_SUGGESTIONS = 5

_lock = threading.Lock()
_heb = None              # normalized -> display title
_vocab = None            # set of normalized romanized words


def _read_json(path):
    try:
        return json.loads(Path(path).read_text("utf-8"))
    except (OSError, ValueError):
        return []


def _hebrew_titles():
    out = {}

    def add(t):
        if t and is_hebrew_script(t):
            n = normalize_title(t.split(" : ")[0])
            if len(n) >= 3:
                out.setdefault(n, t.split(" : ")[0].strip())

    for r in _read_json(HERE / "iyp_titles.json"):
        add(r.get("title"))
    for r in _read_json(HERE / "jpress_titles.json"):
        for part in (r.get("title") or "").split(" - "):
            add(part.strip())
    for r in _read_json(ROOT / "cache" / "union_list.json"):
        add(r.get("title"))
    for r in _read_json(ROOT / "cache" / "otzar_books.json"):
        if isinstance(r, list) and len(r) > 1:
            add(r[1])
    return out


def _romanized_vocab():
    words = set()

    def add(t):
        if t and not is_hebrew_script(t):
            words.update(w for w in normalize_title(t).split() if len(w) >= 3)

    # optional local catalog lists (columns "title" and "variant_titles", separated by |)
    for master in sorted((ROOT / "data" / "master").glob("*.csv")):
        with open(master, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                add(r.get("title"))
                for v in (r.get("variant_titles") or "").split("|"):
                    add(v)
    for r in _read_json(HERE / "jpress_titles.json"):
        for part in (r.get("title") or "").split(" - "):
            add(part.strip())
    db = ROOT / "cache" / "hathifiles.sqlite"
    if db.exists():
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            for (tn,) in con.execute("select title_norm from bibs where lang in ('yid', 'heb')"):
                words.update(w for w in (tn or "").split() if len(w) >= 3)
            con.close()
        except sqlite3.Error:
            pass
    return words


def _load():
    global _heb, _vocab
    with _lock:
        if _heb is None:
            _heb, _vocab = _hebrew_titles(), _romanized_vocab()
    return _heb, _vocab


def suggest(title="", title_original=""):
    """-> list of {"title": ..., "script": "hebrew"|"latin"} close to what was typed."""
    heb_titles, vocab = _load()
    out = []
    for typed in (title_original, title):
        if typed and is_hebrew_script(typed):
            q = normalize_title(typed.split(" : ")[0])
            for n, score, _ in process.extract(q, list(heb_titles), scorer=fuzz.ratio, limit=8,
                                               score_cutoff=TITLE_CUTOFF):
                if n != q:
                    out.append({"title": heb_titles[n], "script": "hebrew"})
    if title and not is_hebrew_script(title) and vocab:
        words = normalize_title(title).split()
        fixed, changed = [], False
        for w in words:
            if len(w) < 3 or w in vocab:
                fixed.append(w)
                continue
            best = process.extractOne(w, vocab, scorer=fuzz.ratio, score_cutoff=WORD_CUTOFF)
            if best and best[0] != w:
                fixed.append(best[0])
                changed = True
            else:
                fixed.append(w)
        if changed:
            out.insert(0, {"title": " ".join(fixed).capitalize(), "script": "latin"})
    seen, unique = set(), []
    for s in out:
        if s["title"] not in seen:
            seen.add(s["title"])
            unique.append(s)
    return unique[:MAX_SUGGESTIONS]
