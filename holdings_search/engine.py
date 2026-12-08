"""Run a Query against many connectors and collect scored hits."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace

from .connectors import list_connectors
from datetime import date

from .http import FetchError, RateLimited, watch_oldest, watch_start
from .matching import ACCEPT, REVIEW, score_hit
from .models import Hit, Query


@dataclass
class SourceResult:
    connector_id: str
    hits: list[Hit] = field(default_factory=list)      # scored, best first, >= min_score
    candidates: int = 0                               # raw hits before scoring/filtering
    error: str = ""
    # where the answer came from: ("live", "<date searched>") or ("<list name>", "<list date>")
    data: str = "live"
    as_of: str = ""


def search_source(connector, query: Query, min_score=REVIEW) -> SourceResult:
    res = SourceResult(connector.id)
    watch_start()
    try:
        raw = connector.search(query)
    except RateLimited as e:
        res.error = f"rate limited ({e.source})"
        return res
    except FetchError as e:
        res.error = str(e)
        return res
    except Exception as e:  # a broken connector must not sink the whole run
        res.error = f"{type(e).__name__}: {e}"
        return res
    res.candidates = len(raw)
    # date the data: a saved list or export -> its date; a live search -> today, or the
    # day of the earlier search whose cached answer was reused
    snap = connector.snapshot() if hasattr(connector, "snapshot") else None
    cached = watch_oldest()
    searched = date.fromtimestamp(cached).isoformat() if cached else date.today().isoformat()
    hybrid = getattr(connector, "hybrid", False)      # list first, live search when the list has nothing (CJH)
    if snap and not hybrid:
        for h in raw:
            h.raw.setdefault("as_of", snap[1])
            h.raw.setdefault("data", snap[0])
    if snap and (raw and all(h.raw.get("as_of") for h in raw) or (not raw and not hybrid)):
        res.data, res.as_of = snap
    else:
        res.data, res.as_of = "live", searched
    scored = [score_hit(query, h) for h in raw]
    res.hits = sorted((h for h in scored if h.score >= min_score), key=lambda h: -h.score)
    return res


# Digital sources that can also look a record up by OCLC number, ISSN or LCCN
BY_IDENTIFIER = {"hathitrust"}
MAX_ID_LOOKUPS = 6


def catalog_identifiers(results, query):
    """(oclc, issn, lccn) of the records libraries matched well, other than the query's own:
    a library's record often carries the identifier under which a scan is catalogued
    (Harvard's Tsukunft has the ISSN of a HathiTrust copy the title search misses)."""
    out = []
    for res in results.values():
        for h in res.hits:
            if h.score < ACCEPT or "wildcard" in h.flags or not h.physical:
                continue
            ids = (h.oclc or "", h.issn or "", h.lccn or "")
            if any(ids) and ids not in out and ids != (query.oclc, query.issn, query.lccn):
                out.append(ids)
    return out[:MAX_ID_LOOKUPS]


def follow_up(connector, query, results, min_score=REVIEW):
    """Search `connector` again with each identifier found in the libraries' matching
    records, adding the records found that way (flagged "found_via_catalog")."""
    res = results.get(connector.id)
    if res is None or res.error or connector.id not in BY_IDENTIFIER:
        return
    seen = {h.record_id for h in res.hits}
    for oclc, issn, lccn in catalog_identifiers(results, query):
        more = search_source(connector, replace(query, oclc=oclc, issn=issn, lccn=lccn), min_score)
        for h in more.hits:
            if h.record_id not in seen and h.score_notes.startswith("same "):
                seen.add(h.record_id)
                h.flags.append("found_via_catalog")
                h.score_notes += " as a library's matching record"
                res.hits.append(h)


def search_all(connectors, query, pool, min_score=REVIEW, progress=None) -> dict[str, SourceResult]:
    """Every source at once, then the identifier follow-ups (see follow_up).
    progress: optional object told when each source starts (started(id)) and answers
    (answered(id, error)), e.g. for the web tool's waiting page."""
    def run(c):
        if progress:
            progress.started(c.id)
        res = search_source(c, query, min_score)
        if progress:
            progress.answered(c.id, bool(res.error))
        return res
    futures = {c.id: pool.submit(run, c) for c in connectors}
    results = {cid: f.result() for cid, f in futures.items()}
    for c in connectors:
        follow_up(c, query, results, min_score)
    return results


def search(query: Query, connector_ids=None, min_score=REVIEW, workers=8) -> dict[str, SourceResult]:
    connectors = [c for c in list_connectors(available_only=True)
                  if connector_ids is None or c.id in connector_ids]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return search_all(connectors, query, pool, min_score)
