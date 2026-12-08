"""HTTP plumbing shared by all connectors: one session, a per-source
polite delay, an on-disk response cache, and API-key lookup."""

import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

import requests

USER_AGENT = "jewish-periodicals-finder/1.0 (+https://tsaytshriftn.yiddish.nu; Jewish periodicals holdings research)"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CACHE_PATH = Path(os.environ.get("HOLDINGS_CACHE", PROJECT_ROOT / "cache" / "http_cache.sqlite"))


class FetchError(Exception):
    """HTTP failure. The message never includes the URL, which may carry an
    API key."""

    def __init__(self, source, status, body=""):
        self.source, self.status, self.body = source, status, body
        super().__init__(f"{source}: HTTP {status}")


class RateLimited(FetchError):
    """Raised when a source answers 429, so callers can stop hammering it."""

    def __init__(self, source, body=""):
        super().__init__(source, 429, body)


def get_api_key(name):
    """Look up an API key: env var HOLDINGS_<NAME>_KEY first, then a file
    named by HOLDINGS_<NAME>_KEY_FILE (a Docker secret), then a
    `.<name>-key` file in the project root (e.g. `.nli-api-key`)."""
    var = f"HOLDINGS_{name.upper().replace('-', '_')}_KEY"
    env = os.environ.get(var)
    if env:
        return env.strip()
    path = os.environ.get(var + "_FILE")
    if path and Path(path).exists():
        return _key_from_text(Path(path).read_text())
    for fname in (f".{name}-key", f".{name}-api-key"):
        p = PROJECT_ROOT / fname
        if p.exists():
            return _key_from_text(p.read_text())
    return None


_KEY_FIELDS = ("x-api-key", "api_key", "apikey", "key", "token")


def _key_from_text(text):
    """A key file holds either the bare key or a pasted JSON config (e.g. an
    MCP server entry with headers: {"X-API-Key": ...}); find the key in it."""
    text = text.strip()
    if not text.startswith("{"):
        return text

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k.lower() in _KEY_FIELDS and isinstance(v, str) and v.strip():
                    return v.strip()
            for v in o.values():
                if (found := walk(v)):
                    return found
        return None
    try:
        return walk(json.loads(text))
    except ValueError:
        return None


class ResponseCache:
    """SQLite cache of raw response bodies keyed by source + request. Safe
    to share across threads (one connection per thread)."""

    def __init__(self, path=CACHE_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        with self._conn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS responses (key TEXT PRIMARY KEY, source TEXT, "
                      "fetched REAL, body TEXT)")

    def _conn(self):
        if not hasattr(self._local, "conn"):
            self._local.conn = sqlite3.connect(self.path)
        return self._local.conn

    @staticmethod
    def make_key(source, url, params):
        blob = json.dumps([source, url, sorted((params or {}).items())], ensure_ascii=False, default=str)
        return hashlib.sha256(blob.encode()).hexdigest()

    def get(self, key, max_age_days):
        row = self._conn().execute("SELECT fetched, body FROM responses WHERE key=?", (key,)).fetchone()
        if row and (time.time() - row[0]) < max_age_days * 86400:
            _note_cached(row[0])
            return row[1]
        return None

    # Sources whose answers are reused for longer than the default 30 days (their fetch() max_age_days)
    KEEP_DAYS = {"otzar": 90, "worldcat_parsebot": 90, "hebrewbooks": 365}

    def prune(self, default_days=30):
        """Delete answers too old to be reused (older than their source's max age). Returns how many."""
        now, n = time.time(), 0
        with self._conn() as c:
            for src, days in self.KEEP_DAYS.items():
                n += c.execute("DELETE FROM responses WHERE source=? AND fetched < ?", (src, now - days * 86400)).rowcount
            marks = ",".join("?" * len(self.KEEP_DAYS))
            n += c.execute(f"DELETE FROM responses WHERE source NOT IN ({marks}) AND fetched < ?",
                           (*self.KEEP_DAYS, now - default_days * 86400)).rowcount
        return n

    def put(self, key, source, body):
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO responses VALUES (?,?,?,?)", (key, source, time.time(), body))


# When a search reuses cached answers, remember when the oldest of them was fetched,
# so results can say "searched <date>" truthfully. Per thread: each source runs in its own.
_watch = threading.local()


def watch_start():
    _watch.oldest = None


def watch_oldest():
    """Fetch time (epoch) of the oldest cached answer used since watch_start(), or None."""
    return getattr(_watch, "oldest", None)


def _note_cached(t):
    if hasattr(_watch, "oldest") and (_watch.oldest is None or t < _watch.oldest):
        _watch.oldest = t


_session = requests.Session()
_session.headers["User-Agent"] = USER_AGENT
_cache = None
_last_call = {}
_lock = threading.Lock()


def cache():
    global _cache
    if _cache is None:
        _cache = ResponseCache()
    return _cache


def fetch(source, url, params=None, headers=None, secret_params=None, delay=1.0, max_age_days=30,
          timeout=30, use_cache=True, retries=2, no_retry_if=None):
    """GET `url` and return the body text, using the cache when fresh.
    Waits at least `delay` seconds between live calls to the same source.
    API keys go in `headers` or `secret_params`, which are never part of the
    cache key (so changing keys doesn't invalidate the cache)."""
    key = ResponseCache.make_key(source, url, params)
    if use_cache:
        body = cache().get(key, max_age_days)
        if body is not None:
            return body

    for attempt in range(retries + 1):
        with _lock:
            wait = _last_call.get(source, 0) + delay - time.time()
            if wait > 0:
                time.sleep(wait)
            _last_call[source] = time.time()
        try:
            resp = _session.get(url, params={**(params or {}), **(secret_params or {})},
                                headers=headers, timeout=timeout)
        except requests.RequestException as e:
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise FetchError(source, type(e).__name__) from None
        if resp.status_code == 429:
            raise RateLimited(source, resp.text[:500])
        if resp.status_code >= 500 and attempt < retries and not (no_retry_if and no_retry_if in resp.text):
            time.sleep(2 * (attempt + 1))
            continue
        if resp.status_code >= 400:
            raise FetchError(source, resp.status_code, resp.text[:500])
        break
    body = resp.text
    if use_cache:
        cache().put(key, source, body)
    return body
