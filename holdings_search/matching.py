"""Score how likely a connector's Hit is the same title as the Query.

Score is 0-100 and comes with plain-language notes, so a librarian can see
*why* a match was accepted. Signals, strongest first:
  - shared identifier (OCLC / ISSN / MMS id)  -> near-certain
  - title similarity, compared script-to-script (Hebrew with Hebrew,
    transliteration with transliteration)
  - record type (serial vs. book / score / recording / archival folder)
  - place of publication agreement
  - year overlap between the query's run and the hit's dates
"""

import re

from .models import Hit, Query
from .normalize import hebrew_defective, is_hebrew_script, normalize_title, places_agree, similarity, strip_article

ACCEPT = 80           # default: hits at or above this are treated as matches
MIN_TITLE_FOR_ACCEPT = 85   # weaker titles can reach "possible" but never "match" on bonuses alone
RUN_SLACK = 2         # years of slack for catalog date imprecision
REVIEW = 65           # between REVIEW and ACCEPT: shown as "possible match"

SERIAL_TYPES = {"serial", "journal", "periodical", "newspaper", "jrnl", "news", ""}
NON_SERIAL_TYPES = {"book", "monograph", "score", "reccomm", "recethno", "ebook", "archive", "image", "video"}


def _lccn(v):
    """'a 50008017 //r84' -> 'a50008017'"""
    return re.sub(r"\s+", "", (v or "").split("//")[0])


def _title_score(query: Query, hit: Hit):
    s, _, _, _ = _title_match(query, hit)
    return s


def _title_match(query: Query, hit: Hit):
    """(best title similarity, whether it came only from one of query.other_titles,
    whether it came only from the hit's title being the opening words of the query's)."""
    main = {t for t in (query.title, query.title_original) if t}
    best, via_other, prefix, pair = None, False, False, None
    # the hit's alternative titles too (a list's or catalog's other titles: "Mosaisk Ugeblad"
    # for Dos vokhenblat); a match through one counts like a match through an other title
    alt = [t for t in ((hit.raw or {}).get("addtitle") or [])[:4] if isinstance(t, str) and t]
    for ht in (hit.title, hit.title_original, *alt):
        if not ht:
            continue
        hit_alt = ht in alt and ht not in (hit.title, hit.title_original)
        # compare script to script, against the main title and any other titles
        for q in (t for t in query.all_titles() if is_hebrew_script(t) == is_hebrew_script(ht)):
            a, b = normalize_title(q), normalize_title(ht)
            s = max(similarity(a, b), similarity(strip_article(a), strip_article(b)))
            # Hebrew spelled with or without vav/yod (הדואר / הדאר): compare the defective forms too
            if is_hebrew_script(a):
                da, db = hebrew_defective(a), hebrew_defective(b)
                if (da, db) != (a, b):
                    s = max(s, similarity(da, db) - 1)          # a hair below an exact-spelling match
            # One side catalogued with a colon, the other without ("ha-ʻEt : ʻiton medini
            # ṿe-sifruti" vs "ha-ʻEt ʻiton medini ṿe-sifruti"): compare the full titles,
            # when one main title is how the other's full title begins.
            fa, fb = normalize_title(q, True), normalize_title(ht, True)
            if (fa, fb) != (a, b) and ((fa + " ").startswith(b + " ") or (fb + " ").startswith(a + " ")):
                s = max(s, similarity(fa, fb))
            # The hit gives only the opening words of a title catalogued without a colon
            # (JPress "העת" for "העת עתון מדיני וספרותי"): a title match, but one that
            # needs the years or place to agree.
            p = False
            if (s < ACCEPT and len(b) >= 3 and fb == b and fa == a and (a + " ").startswith(b + " ")
                    and len(a.split()) - len(b.split()) >= 2):      # the rest reads like a subtitle
                s, p = 100.0, True
            if best is None or s > best or (s == best and (q in main and not p and not hit_alt)):
                best, via_other, prefix, pair = s, (q not in main) or hit_alt, p, (a, b)
    swap = _word_swap(*pair) if pair and best is not None and best < 97 and not prefix else None
    return best, via_other, prefix, swap


def _word_swap(a, b):
    """A content word on each side with no near-match on the other: 'di idishe arbayter
    shtime' vs 'di idishe bekers shtime' -> ('arbayter', 'bekers'). Spelling variants
    (idishe / yidishe) still count as matching words."""
    wa, wb = a.split(), b.split()
    lone = lambda ws, other: [w for w in ws if len(w) >= 4 and not any(similarity(w, o) >= 75 for o in other)]
    la, lb = lone(wa, wb), lone(wb, wa)
    return (la[0], lb[0]) if la and lb else None


SHORT_TITLE_WORDS = 2


def _short_title(query: Query):
    """True when every available form of the query title has at most two
    words (leading article not counted)."""
    forms = [strip_article(normalize_title(x)) for x in (query.title, query.title_original) if x]
    return bool(forms) and all(len(f.split()) <= SHORT_TITLE_WORDS for f in forms)


def _run_bounds(query: Query):
    """(start, end) of the publication run, reading MARC partial dates like
    '193u' (stored as 193) as the end of that decade/century; (None, None)
    when either end is unknown."""
    def widen(y, hi):
        if not y:
            return None
        for digits in (3, 2):
            if len(str(y)) == digits:
                pad = 4 - digits
                return y * 10 ** pad + (10 ** pad - 1 if hi else 0)
        return y if y >= 1000 else None
    start, end = widen(query.start_year, False), widen(query.end_year, True)
    return (start, end) if start and end and end >= start else (None, None)


def _query_years(query: Query):
    if query.held_years:
        return set(query.held_years)
    if query.start_year:
        return set(range(query.start_year, (query.end_year or query.start_year) + 1))
    return set()


def score_hit(query: Query, hit: Hit) -> Hit:
    notes = []

    # Identifiers: exact, so they decide on their own.
    for name, qv, hv in (("OCLC", query.oclc, hit.oclc), ("ISSN", query.issn, hit.issn),
                         ("LCCN", _lccn(query.lccn), _lccn(hit.lccn)),
                         ("MMS id", query.mms_id, hit.record_id)):
        if qv and hv and qv.strip() == hv.strip():
            hit.score, hit.score_notes = 100.0, f"same {name}"
            return hit

    t, via_other, prefix_only, swap = _title_match(query, hit)
    if t is None:
        hit.score, hit.score_notes = 0.0, "no comparable title"
        return hit
    score = t
    notes.append(f"title {t:.0f}")

    rtype = (hit.record_type or "").lower()
    if query.is_serial:
        if rtype in NON_SERIAL_TYPES:
            score -= 30
            notes.append(f"record is a {rtype}, not a periodical")
        elif rtype in SERIAL_TYPES and rtype:
            score += 5
            notes.append("periodical record")

    agree = places_agree(query.place, hit.place)
    if agree is True:
        score += 8
        notes.append("place agrees")
    elif agree is False:
        score -= 15
        notes.append(f"place differs ({hit.place})")

    # Year overlap supports identity, but its absence doesn't refute it: a
    # digitized run often covers other volumes of the same title. Coverage
    # gaps are reported separately, not penalized here.
    qy = _query_years(query)
    if qy and hit.years and qy & hit.years:
        score += 5
        notes.append("years overlap")
    # ...unless the query gives the title's whole publication run and the hit
    # falls entirely outside it: then it can't be a copy of this periodical.
    outside_run = False
    # The record's own publication start (MARC 008 date1, or Primo's creation date) --
    # not holdings years: three New York "Yugnṭ"s began in 1923, 1926 and 1932.
    pub_start = str((hit.raw or {}).get("pub_start") or (hit.raw or {}).get("date1") or "")
    q_start = query.start_year if query.start_year and query.start_year >= 1000 else None
    if q_start and re.fullmatch(r"\d{4}", pub_start) and abs(int(pub_start) - q_start) > RUN_SLACK:
        outside_run = True
        notes.append(f"began {pub_start}, not {q_start}")
    start, end = _run_bounds(query)
    # Start year known only roughly ("194-") but the run's end is known: a hit that
    # began outside the run can't be it ("Unity", New York 1992, for a 1940s Eynikayt).
    if (not outside_run and not q_start and start and end and re.fullmatch(r"\d{4}", pub_start)
            and not start - RUN_SLACK <= int(pub_start) <= end + RUN_SLACK):
        outside_run = True
        notes.append(f"began {pub_start}, outside the run {start}-{end}")
    if not query.held_years and start and end and hit.years:
        if min(hit.years) > end + RUN_SLACK or max(hit.years) < start - RUN_SLACK:
            outside_run = True
            notes.append(f"dated outside the run {start}-{end}")

    # Same-name periodicals from different cities are usually different
    # publications, so a known place mismatch caps the hit at "possible".
    # Short titles (בית יעקב, דער אמת, Tsukunft) name many unrelated
    # publications, so a title match alone isn't enough: something else --
    # place or years -- has to agree before it counts as a match.
    uncorroborated = False
    if _short_title(query) and agree is not True and "years overlap" not in notes:
        uncorroborated = True
        notes.append("short title with no place/year agreement")
    # A source that never records the place (Europeana) can't rule out a same-name periodical
    # from another city, so for a short title a year alone isn't enough (Havana's Oyfgang, 1927,
    # vs. a Polish Oyfgang of the same year).
    elif _short_title(query) and agree is not True and "no_place_data" in (hit.flags or []):
        uncorroborated = True
        notes.append("short title; this source gives no place to confirm it")

    # A match through a variant title only ("Unity" for Eynikayt) needs the place to agree:
    # short parallel or translated titles name many unrelated publications.
    other_only = via_other and agree is not True
    if other_only:
        notes.append("matched an other title, place not confirmed")

    # Titles that differ by a whole word (arbayṭer / beḳers shṭime) are different
    # publications more often than variant spellings: never more than "possible".
    if swap:
        notes.append(f"titles differ: {swap[0]} / {swap[1]}")

    prefix_unsupported = prefix_only and agree is not True and "years overlap" not in notes
    if prefix_unsupported:
        notes.append("title is only the opening words, no place/year agreement")

    if (t < MIN_TITLE_FOR_ACCEPT or agree is False or outside_run or uncorroborated or other_only
            or prefix_unsupported or swap):
        score = min(score, ACCEPT - 1)
    hit.score = max(0.0, min(100.0, score))
    hit.score_notes = "; ".join(notes)
    return hit


def verdict(score):
    if score is None:
        return ""
    if score >= ACCEPT:
        return "match"
    if score >= REVIEW:
        return "possible"
    return "no"
