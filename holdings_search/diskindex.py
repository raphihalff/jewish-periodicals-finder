"""Large saved lists (the CJH export, the Otzar title list) kept on disk in SQLite instead of in memory.

Matching only needs the titles, so those stay in memory; the full records are read from SQLite when a
title matches. The SQLite file is built from the JSON file on first use and rebuilt whenever the JSON
changes (its size and modification time are stored in the file), so updating the JSON is all it takes.
"""

import json
import os
import sqlite3
import threading
from pathlib import Path

_lock = threading.Lock()


def _stamp(src: Path) -> str:
    st = src.stat()
    return f"{st.st_size}:{int(st.st_mtime)}"


def open_index(src: Path, db: Path, build) -> Path:
    """Return the path of an up-to-date SQLite index of `src`, building it with
    `build(conn, src)` (which creates and fills its tables) when missing or stale."""
    with _lock:
        if db.exists():
            try:
                with sqlite3.connect(db) as c:
                    if c.execute("select value from meta where key='source'").fetchone() == (_stamp(src),):
                        return db
            except sqlite3.Error:
                pass
        db.parent.mkdir(parents=True, exist_ok=True)
        tmp = db.with_suffix(".building")
        tmp.unlink(missing_ok=True)
        with sqlite3.connect(tmp) as c:
            c.execute("pragma journal_mode=off")
            c.execute("create table meta (key text primary key, value text)")
            build(c, src)
            c.execute("insert into meta values ('source', ?)", (_stamp(src),))
        os.replace(tmp, db)
        return db


def reader(db: Path) -> sqlite3.Connection:
    """A read-only connection (one per call: searches run in many threads)."""
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def loads(s):
    return json.loads(s)
