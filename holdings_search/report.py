"""Turn raw search results into the answers people ask for: which
libraries hold a title, and where (and how openly) it can be read online.
Shared by the web tool and batch reports (e.g. a spreadsheet of a whole
collection), so both report the same thing.

`sources` everywhere is {connector_id: {"error": str, "hits": [hit dict]}},
the shape a batch run stores (see hit_dict).
"""

from .models import Hit

ACCEPT, REVIEW = 80, 65
BRANDEIS = (42.3660, -71.2595)
CJH_LABEL = "CJH (YIVO, LBI, AJHS…)"


SHORT = {"harvard": "Harvard", "mit": "MIT", "bc": "Boston College", "bu": "Boston Univ.", "tufts": "Tufts",
         "brown": "Brown", "yale": "Yale", "nyu": "NYU", "jts": "JTS", "columbia": "Columbia", "cjh": CJH_LABEL, "nypl": "NYPL",
         "princeton": "Princeton", "penn": "Penn", "cornell": "Cornell", "loc": "Library of Congress",
         "nli_catalog": "NLI (Jerusalem)", "rutgers": "Rutgers", "jhu": "Johns Hopkins", "ufl": "Florida", "umich": "Michigan", "uli": "Israel (ULI)", "tau": "Tel Aviv Univ.", "bgu": "Ben-Gurion Univ."}


PLATFORM_NAMES = {"hathitrust": "HathiTrust", "hebrewbooks": "HebrewBooks", "jpress": "JPress (NLI Historical Jewish Press)",
                  "google books": "Google Books", "internet archive": "Internet Archive", "otzar": "Otzar HaHochma",
                  "compact memory": "Compact Memory", "kotar": "Kotar", "כותר": "Kotar", "proquest": "ProQuest", "jstor": "JSTOR",
                  "univ. of florida digital collections": "Univ. of Florida Digital Collections",
                  "digital library of the caribbean": "Digital Library of the Caribbean"}



def hit_dict(h: Hit):
    """A scored Hit as plain JSON-able data."""
    return {"source": h.source, "institution": h.institution, "title": h.title, "place": h.place,
            "dates": h.dates, "location": h.location, "call_number": h.call_number, "holdings": h.holdings,
            "physical": h.physical, "digital": h.digital.name, "url": h.url, "score": round(h.score, 1),
            "notes": h.score_notes, "flags": h.flags, "record_id": h.record_id,
            "oclc": h.oclc, "issn": h.issn, "lccn": h.lccn,
            "as_of": h.raw.get("as_of", ""), "data": h.raw.get("data", "")}


def fmt_date(iso):
    """'2026-11-20' -> '20 Nov 2026' ('' stays '')."""
    import datetime
    try:
        return datetime.date.fromisoformat(iso).strftime("%-d %b %Y")
    except (TypeError, ValueError):
        return iso or ""


def data_note(h):
    """'CJH catalog export, 20 Nov 2026' for a hit from a saved list or export; '' for live."""
    return f"{h.get('data')}, {fmt_date(h.get('as_of'))}" if h.get("data") and h.get("as_of") else ""


def platform_of(h):
    src = h["source"]
    if src == "hebrewbooks":
        return "HebrewBooks"
    if src == "otzar":
        return "Otzar HaHochma"
    if src == "hathitrust":
        return "HathiTrust"
    if src == "internet_archive":
        return "Internet Archive"
    if src == "europeana":          # name the library that holds the scans
        return (h.get("location") or "Europeana") + " (via Europeana)"
    if src == "uli":                # ULI's free scans (NLI, HebrewBooks...) and merged licensed access
        loc = (h.get("location") or "").strip()
        low = loc.lower()
        if low == "national library of israel":
            return "NLI"
        return next((v for k, v in PLATFORM_NAMES.items() if k in low), None) or loc or "Israel Union List"
    if src == "archive_yiddish":
        return "Sharing is Caring Archive (articles)"
    if src == "loc_newspapers":
        return "Library of Congress (Chronicling America)"
    if src in ("niborski",):         # a scan link from a curated list: name the host
        return h.get("location") or "E. Niborski list link"
    if src == "iyp":                # a scan link listed by the Index to Yiddish Periodicals: name the host
        return h.get("location") or "Index to Yiddish Periodicals link"
    name = (h.get("location") or h.get("institution") or "").strip()
    low = name.lower()
    for k, v in PLATFORM_NAMES.items():
        if k in low:
            return v
    if src == "union_list":        # the Union List names the depository itself
        return name or "OSU Union List"
    if src in ("nli", "nli_catalog"):
        if not name or "national library" in low:
            return "NLI"
        return name if "nli" in low or "shef" in low else f"NLI e-resource ({name})"
    # another library's licensed e-resource (Alma AVE): say whose
    inst = SHORT.get(src, h.get("institution") or src)
    return f"{inst} e-resource" + (f" ({name})" if name and name != h.get("institution") else "")


def summarize(sources, physical_ids):
    """One title's search results -> holdings per library + digital summary."""
    held, holdings_text = {}, {}
    digital, possible = [], []
    for sid, res in sources.items():
        for h in res.get("hits", []):
            if h["score"] < REVIEW:
                continue
            if h["physical"] and sid in physical_ids:
                if h["score"] >= ACCEPT:
                    mark = "rec" if "no_inventory_listed" in h["flags"] or "no_holdings_data" in h["flags"] else "Y"
                    if sid == "cjh":
                        inst = h["institution"].replace("Institute for Jewish Research", "").strip() or "CJH"
                        mark = inst if held.get(sid, "") in ("", inst) else "multiple"
                    held[sid] = "Y" if held.get(sid) == "Y" else mark if held.get(sid) in (None, "?") else held[sid]
                    if h.get("holdings"):
                        holdings_text.setdefault(sid, []).append(h["holdings"])
                elif sid not in held:
                    held[sid] = "?"          # only a weaker (65-79) match at this library
            elif not h["physical"] and h["digital"] in ("OPEN", "RESTRICTED", "ONSITE_ONLY"):
                hold = " · ".join(x for x in (h.get("holdings", ""), data_note(h)) if x)
                entry = (platform_of(h), h["digital"], "search_only" in h["flags"] or "lending_library" in h["flags"],
                         h.get("url", ""), hold, h["score"])
                (digital if h["score"] >= ACCEPT else possible).append(entry)
    return held, holdings_text, digital, possible


ARTICLES_ONLY = {"Sharing is Caring Archive (articles)"}


def digital_status(digital, possible, ecopy):
    # A few articles from a periodical (the Sharing is Caring Archive) are listed with the
    # digital copies, but don't make the periodical itself "open online"
    digital = [d for d in digital if d[0] not in ARTICLES_ONLY]
    if any(d[1] == "OPEN" and not d[2] for d in digital):
        return "Open online"
    if any(d[1] == "RESTRICTED" and not d[2] for d in digital) or ecopy:
        return "Subscription"
    if digital:
        return "Search-only scan"
    if possible:
        return "Unconfirmed match"
    return "None found"


def best_link(digital):
    rank = {"OPEN": 0, "RESTRICTED": 1, "ONSITE_ONLY": 2}
    good = sorted((d for d in digital if d[3]), key=lambda d: (d[2], rank.get(d[1], 3), -d[5]))
    return good[0][3] if good else ""
