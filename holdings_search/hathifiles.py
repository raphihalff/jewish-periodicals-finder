"""Local HathiTrust index built from the Hathifiles (HathiTrust's official
monthly bulk file of every volume: https://www.hathitrust.org/hathifiles).

Why: HathiTrust's Bib API sits behind Cloudflare, which refuses automated
clients from many server addresses; the Hathifiles are published for bulk
use. A local index also allows matching by title, not only by OCLC/ISSN/LCCN.

What is kept: every serial (bib format SE) in any language -- Jewish
periodicals appear in German, English, Russian, Polish... -- plus every
Hebrew, Yiddish, Ladino, Judeo-Arabic, Judeo-Persian or Aramaic item.

  python -m holdings_search.hathifiles build <hathi_full_YYYYMMDD.txt.gz> <out.sqlite>
"""

import gzip
import re
import sqlite3
import sys
import time
from pathlib import Path

from .http import PROJECT_ROOT
from .normalize import normalize_title

DB_PATH = PROJECT_ROOT / "cache" / "hathifiles.sqlite"
JEWISH_LANGS = {"heb", "yid", "lad", "jrb", "jpr", "arc"}
FIELDS = ["htid", "access", "rights", "ht_bib_key", "description", "source", "source_bib_num", "oclc_num", "isbn",
          "issn", "lccn", "title", "imprint", "rights_reason_code", "rights_timestamp", "us_gov_doc_flag",
          "rights_date_used", "pub_place", "lang", "bib_fmt", "collection_code", "content_provider_code",
          "responsible_entity_code", "digitization_agent_code", "access_profile_code", "author"]
COL = {f: i for i, f in enumerate(FIELDS)}


def norm_issn(v):
    v = re.sub(r"[^0-9Xx]", "", v or "").upper()
    return v if len(v) == 8 else ""


def norm_lccn(v):
    return re.sub(r"\s+", "", (v or "").split("/")[0]).lower()


def norm_oclc(v):
    return re.sub(r"\D", "", v or "").lstrip("0")


def build(src, out):
    """Stream the Hathifiles (gzip) into a fresh SQLite index at `out`."""
    tmp = Path(str(out) + ".building")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript("""
        pragma journal_mode=off; pragma synchronous=off;
        create table items (htid text primary key, bib text, access text, rights text, description text,
                            title text, imprint text, pub_place text, lang text, fmt text, date_used text);
        create table ident (kind text, value text, bib text);
        create table bibs (bib text primary key, title text, title_norm text, imprint text, lang text, fmt text);
        create virtual table bib_titles using fts5(title_norm, bib unindexed, tokenize='unicode61 remove_diacritics 2');
        create table meta (k text primary key, v text);
    """)
    kept = seen = 0
    bibs_done = set()
    items, idents, bibs = [], [], []
    started = time.time()
    with gzip.open(src, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            seen += 1
            c = line.rstrip("\n").split("\t")
            if len(c) < len(FIELDS):
                continue
            fmt, lang = c[COL["bib_fmt"]], c[COL["lang"]]
            if fmt != "SE" and lang not in JEWISH_LANGS:
                continue
            kept += 1
            bib = c[COL["ht_bib_key"]]
            items.append((c[COL["htid"]], bib, c[COL["access"]], c[COL["rights"]], c[COL["description"]],
                          c[COL["title"]], c[COL["imprint"]], c[COL["pub_place"]], lang, fmt, c[COL["rights_date_used"]]))
            if bib not in bibs_done:
                bibs_done.add(bib)
                title = c[COL["title"]]
                tn = normalize_title(title)
                bibs.append((bib, title, tn, c[COL["imprint"]], lang, fmt))
                for o in c[COL["oclc_num"]].split(","):
                    if norm_oclc(o):
                        idents.append(("oclc", norm_oclc(o), bib))
                for i in re.split(r"[,;]", c[COL["issn"]]):
                    if norm_issn(i):
                        idents.append(("issn", norm_issn(i), bib))
                for lc in c[COL["lccn"]].split(","):
                    if norm_lccn(lc):
                        idents.append(("lccn", norm_lccn(lc), bib))
            if len(items) >= 20000:
                _flush(db, items, idents, bibs)
                items, idents, bibs = [], [], []
            if seen % 2_000_000 == 0:
                print(f"  {seen:,} lines read, {kept:,} kept ({time.time() - started:.0f}s)", flush=True)
    _flush(db, items, idents, bibs)
    db.executescript("""
        create index ident_lookup on ident(kind, value);
        create index items_bib on items(bib);
    """)
    db.executemany("insert into meta values (?,?)", [("source", Path(src).name), ("built", time.strftime("%Y-%m-%d")),
                                                    ("lines", str(seen)), ("kept", str(kept))])
    db.commit()
    db.close()
    tmp.replace(out)        # atomic swap: the tool never sees a half-built index
    print(f"Built {out}: {kept:,} of {seen:,} volumes, {len(bibs_done):,} records ({time.time() - started:.0f}s)")


def _flush(db, items, idents, bibs):
    db.executemany("insert or ignore into items values (?,?,?,?,?,?,?,?,?,?,?)", items)
    db.executemany("insert into ident values (?,?,?)", idents)
    db.executemany("insert or ignore into bibs values (?,?,?,?,?,?)", bibs)
    db.executemany("insert into bib_titles(title_norm, bib) values (?,?)", [(b[2], b[0]) for b in bibs if b[2]])
    db.commit()


class Index:
    """Read side, used by the HathiTrust connector."""

    def __init__(self, path=DB_PATH):
        self.path = Path(path)

    def available(self):
        return self.path.exists()

    def _db(self):
        db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
        return db

    def by_identifier(self, oclc="", issn="", lccn=""):
        keys = [("oclc", norm_oclc(oclc)), ("issn", norm_issn(issn)), ("lccn", norm_lccn(lccn))]
        with self._db() as db:
            bibs = []
            for kind, value in keys:
                if value:
                    bibs += [r[0] for r in db.execute("select bib from ident where kind=? and value=?", (kind, value))]
        return list(dict.fromkeys(bibs))

    def by_title(self, title, limit=40):
        """Records whose normalized title contains every word of `title`."""
        words = [w for w in normalize_title(title).split() if len(w) > 1]
        if not words:
            return []
        q = " ".join('"' + w.replace('"', "") + '"' for w in words)
        with self._db() as db:
            return [r[0] for r in db.execute("select bib from bib_titles where bib_titles match ? limit ?", (q, limit))]

    def record(self, bib):
        with self._db() as db:
            b = db.execute("select bib, title, imprint, lang, fmt from bibs where bib=?", (bib,)).fetchone()
            vols = db.execute("select htid, access, description, date_used from items where bib=? order by description",
                              (bib,)).fetchall()
            ids = db.execute("select kind, value from ident where bib=?", (bib,)).fetchall()
        if not b:
            return None
        return {"bib": b[0], "title": b[1], "imprint": b[2], "lang": b[3], "fmt": b[4], "volumes": vols,
                "oclc": [v for k, v in ids if k == "oclc"], "issn": [v for k, v in ids if k == "issn"],
                "lccn": [v for k, v in ids if k == "lccn"]}

    def meta(self):
        with self._db() as db:
            return dict(db.execute("select k, v from meta"))


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "build":
        build(sys.argv[2], sys.argv[3])
    else:
        print(__doc__)
