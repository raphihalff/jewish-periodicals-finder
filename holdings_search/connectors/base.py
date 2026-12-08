"""Connector interface. Every source implements `search(query) -> [Hit]`;
the matcher scores hits afterwards, so connectors should return candidate
records generously and leave judging them to matching.py."""

from abc import ABC, abstractmethod

from ..models import DigitalStatus, Hit, Query


def file_date(path):
    """ISO date a data file was last written, or "" if it is missing."""
    import datetime
    from pathlib import Path
    p = Path(path)
    return datetime.date.fromtimestamp(p.stat().st_mtime).isoformat() if p.exists() else ""


WILD_MAX = 50        # a wildcard search returning more than this is too vague to use
WILD_STEM = 4        # letters kept before the "*"


def wildcard_variants(titles, limit=4):
    """Title forms with one word cut to its first letters plus "*", one word at a time:
    'nyu yorker vokhnblat' -> 'nyu yorker vokh*', 'nyu york* vokhnblat'. Only titles of two
    or more words (the other words keep the search narrow), only words long enough to be
    worth shortening, longest words first (likelier to carry a spelling difference)."""
    from ..normalize import strip_article, title_variants
    out = []
    for v in title_variants(*[t for t in titles if t]):
        words = v.split()
        if len(strip_article(v).split()) < 2:      # "der vweker" is a one-word title: no fallback
            continue
        for i in sorted(range(len(words)), key=lambda i: -len(words[i])):
            if len(words[i]) > WILD_STEM:
                form = " ".join(words[:i] + [words[i][:WILD_STEM] + "*"] + words[i + 1:])
                if form not in out:
                    out.append(form)
    return out[:limit]


class Connector(ABC):
    id: str = ""                 # short stable id, used in output columns
    name: str = ""               # human-readable source name
    kind: str = "physical"       # "physical", "digital", or "both"
    requires_key: str | None = None   # get_api_key() name, if any
    flags: list[str] = []        # caveats shown alongside results, e.g. "third_party_scrape"
    homepage: str = ""
    lat: float | None = None     # physical libraries: location for radius search
    lon: float | None = None

    @abstractmethod
    def search(self, query: Query) -> list[Hit]:
        ...

    def snapshot(self):
        """(name, ISO date) when results come from a saved list or export rather than a live
        search, e.g. ("NLI title list", "2026-11-10"); None for live sources."""
        return None

    def available(self) -> bool:
        """False if a required API key is missing."""
        if not self.requires_key:
            return True
        from ..http import get_api_key
        return bool(get_api_key(self.requires_key))

    def __repr__(self):
        return f"<{type(self).__name__} {self.id}>"


def merge_hits(batches):
    """Flatten several result lists, dropping duplicates of the same record
    and holding location (the same record often comes back for more than one
    title variant)."""
    seen, out = set(), []
    for batch in batches:
        for h in batch:
            key = (h.record_id or h.title, h.location, h.call_number, h.institution)
            if key not in seen:
                seen.add(key)
                out.append(h)
    return out


def scan_link_hits(marc, common, record_url="", skip=()):
    """Open-online hits for a catalog record's links to free scans (MARC 856 to HathiTrust,
    the Internet Archive…), one per platform. Several links (one per volume, as Brandeis
    lists Tsukunft's on archive.org) -> the volumes in the holdings and the record page as
    the link, since it lists them all."""
    from ..normalize import extract_years
    by_platform = {}
    for name, url, label in marc.open_scan_links():
        if name not in skip:
            by_platform.setdefault(name, []).append((url, label))
    hits = []
    for name, links in by_platform.items():
        labels = [lb for _, lb in links if lb]
        holdings = "; ".join(labels)
        hits.append(Hit(**{k: v for k, v in common.items() if k != "raw"}, raw=dict(common.get("raw", {})),
                        physical=False, digital=DigitalStatus.OPEN, location=name, holdings=holdings,
                        years=extract_years(holdings),
                        url=links[0][0] if len(links) == 1 or not record_url else record_url,
                        flags=["linked_from_catalog"]))
    return hits
