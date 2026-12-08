"""Background search jobs for the web tool.

A job is one title or an uploaded list, searched in a chosen set of sources.
Jobs run in two lanes, each one job at a time (titles in order, sources in
parallel): a quick lane for searches of up to QUICK_MAX titles and a list
lane for uploads, so a single-title lookup never waits behind a long list
while the catalogs still see at most two searches at once. Results are
stored per title in SQLite so the page can show progress and survive
restarts. Responses are also cached by holdings_search.http, so searching a
title twice is cheap.
"""

import json
import queue
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from ..connectors import get_connector
from ..engine import search_all
from ..http import PROJECT_ROOT
from ..matching import REVIEW
from ..models import Query
from ..report import hit_dict

DB_PATH = PROJECT_ROOT / "cache" / "web_jobs.sqlite"
_local = threading.local()
QUICK_MAX = 5
RETENTION_DAYS = 90          # searches (and uploaded lists) are deleted this long after they were made
_last_purge = 0.0
_last_cache_prune = 0.0
_queues = {"quick": queue.Queue(), "list": queue.Queue()}
_started = False
_lock = threading.Lock()


def _db():
    if getattr(_local, "conn", None) is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("pragma journal_mode=wal")
        conn.executescript("""
            create table if not exists jobs (id text primary key, created real, status text, params text,
                                             total int, done int, error text);
            create table if not exists items (job_id text, idx int, query text, sources text,
                                              primary key (job_id, idx));
        """)
        _local.conn = conn
    return _local.conn


def expires(created: float) -> float:
    """When a search made at `created` (epoch seconds) is deleted."""
    return created + RETENTION_DAYS * 86400


def purge_expired(now=None):
    """Delete searches older than RETENTION_DAYS (finished or failed ones only). Returns how many."""
    global _last_purge
    now = now or time.time()
    db = _db()
    with db:
        ids = [r[0] for r in db.execute("select id from jobs where created < ? and status not in ('queued','running')",
                                        (now - RETENTION_DAYS * 86400,))]
        for chunk in (ids[i:i + 500] for i in range(0, len(ids), 500)):
            marks = ",".join("?" * len(chunk))
            db.execute(f"delete from items where job_id in ({marks})", chunk)
            db.execute(f"delete from jobs where id in ({marks})", chunk)
    _last_purge = now
    global _last_cache_prune
    if now - _last_cache_prune > 86400:      # daily: drop cached catalog answers too old to be reused
        from ..http import cache
        cache().prune()
        _last_cache_prune = now
    return len(ids)


def create_job(queries: list[Query], params: dict) -> str:
    if time.time() - _last_purge > 3600:    # at most hourly, piggybacking on new searches
        purge_expired()
    job_id = uuid.uuid4().hex[:12]
    db = _db()
    with db:
        db.execute("insert into jobs values (?,?,?,?,?,?,?)",
                   (job_id, time.time(), "queued", json.dumps(params), len(queries), 0, ""))
        db.executemany("insert into items values (?,?,?,?)",
                       [(job_id, i, json.dumps(_query_json(q)), None) for i, q in enumerate(queries)])
    ensure_worker()
    _queues[lane(len(queries))].put(job_id)
    return job_id


def lane(total):
    return "quick" if total <= QUICK_MAX else "list"


def _query_json(q: Query):
    d = asdict(q)
    d["held_years"] = sorted(d["held_years"])
    return d


def get_job(job_id):
    row = _db().execute("select id, created, status, params, total, done, error from jobs where id=?",
                        (job_id,)).fetchone()
    if not row:
        return None
    position = 0
    if row[2] == "queued":           # jobs ahead of this one in the same lane
        same_lane = "total <= ?" if lane(row[4]) == "quick" else "total > ?"
        position = _db().execute(f"select count(*) from jobs where status in ('queued','running') and created < ? "
                                 f"and {same_lane}", (row[1], QUICK_MAX)).fetchone()[0]
    return {"id": row[0], "created": row[1], "status": row[2], "params": json.loads(row[3]), "total": row[4],
            "done": row[5], "error": row[6], "queue_position": position,
            "sources": _progress[row[0]].summary() if row[2] == "running" and row[0] in _progress else None}


def get_items(job_id):
    out = []
    for idx, q, s in _db().execute("select idx, query, sources from items where job_id=? order by idx", (job_id,)):
        out.append({"idx": idx, "query": json.loads(q), "sources": json.loads(s) if s else None})
    return out


class Progress:
    """Which sources have answered for the title being searched now, for the waiting
    page ("18 of 29 sources answered, still waiting for Yale"). In memory only."""

    def __init__(self, ids, idx):
        self.idx, self.total, self.lock = idx, len(ids), threading.Lock()
        self.t0, self.begun, self.took, self.failed = time.time(), {}, {}, set()

    def started(self, cid):
        with self.lock:
            self.begun[cid] = time.time()

    def answered(self, cid, error):
        with self.lock:
            self.took[cid] = time.time() - self.begun.get(cid, self.t0)
            if error:
                self.failed.add(cid)

    def summary(self):
        from ..report import SHORT
        now = time.time()
        with self.lock:
            waiting = sorted(((now - t, cid) for cid, t in self.begun.items() if cid not in self.took), reverse=True)
            took = list(self.took.values())
            failed = len(self.failed)
        name = lambda cid: SHORT.get(cid) or (get_connector(cid).name.replace(" University Library", "")
                                              .replace(" Libraries", "").replace(" Library", ""))
        return {"title": self.idx + 1, "answered": len(took), "total": self.total, "failed": failed,
                "avg_secs": round(sum(took) / len(took), 1) if took else None,
                "elapsed": round(now - self.t0),
                "slowest": [{"name": name(cid), "secs": round(secs)} for secs, cid in waiting[:3] if secs >= 3]}


_progress: dict[str, Progress] = {}


def ensure_worker():
    global _started
    with _lock:
        if _started:
            return
        _started = True
        purge_expired()
        # resume jobs interrupted by a restart
        for jid, total in _db().execute("select id, total from jobs where status in ('queued','running') "
                                        "order by created"):
            _queues[lane(total)].put(jid)
        for name, q in _queues.items():
            threading.Thread(target=_worker, args=(q,), name=f"holdings-jobs-{name}", daemon=True).start()


def _worker(q):
    while True:
        job_id = q.get()
        try:
            _run(job_id)
        except Exception as e:  # never let one job kill the worker
            _progress.pop(job_id, None)
            with _db():
                _db().execute("update jobs set status='failed', error=? where id=?", (f"{type(e).__name__}: {e}", job_id))


def _run(job_id):
    job = get_job(job_id)
    if not job or job["status"] not in ("queued", "running"):
        return
    db = _db()
    with db:
        db.execute("update jobs set status='running' where id=? and status='queued'", (job_id,))
    connectors = [get_connector(cid) for cid in job["params"]["sources"]]
    # Single titles ask every source at once (each source is a different library, so none gets
    # more requests, only sooner); lists keep to 8 at a time, being long and run back to back.
    workers = len(connectors) if lane(job["total"]) == "quick" else 8
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for item in get_items(job_id):
            if item["sources"] is not None:
                continue                         # finished before a restart
            if _cancelled(job_id):
                break
            q = Query(**{**item["query"], "held_years": set(item["query"].get("held_years") or [])})
            _progress[job_id] = Progress([c.id for c in connectors], item["idx"])
            results = search_all(connectors, q, pool, REVIEW, _progress[job_id])
            sources = {cid: {"error": r.error, "hits": [hit_dict(h) for h in r.hits],
                             "data": r.data, "as_of": r.as_of}
                       for cid, r in results.items()}
            with db:
                db.execute("update items set sources=? where job_id=? and idx=?",
                           (json.dumps(sources, ensure_ascii=False), job_id, item["idx"]))
                db.execute("update jobs set done=done+1 where id=?", (job_id,))
    with db:
        db.execute("update jobs set status='done' where id=? and status='running'", (job_id,))
    _progress.pop(job_id, None)


def _cancelled(job_id):
    row = _db().execute("select status from jobs where id=?", (job_id,)).fetchone()
    return not row or row[0] == "cancelled"


def cancel_job(job_id):
    """Stop a queued or running search. A running one stops after the title it is on; titles
    already searched keep their results."""
    db = _db()
    with db:
        n = db.execute("update jobs set status='cancelled' where id=? and status in ('queued','running')",
                       (job_id,)).rowcount
    return n > 0
