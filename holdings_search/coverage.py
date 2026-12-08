"""Does a library's holdings statement cover the year or volume someone wants?

Holdings statements are free text and come in many shapes:
  "v.23:no.10(1918)-v.23:no.11(1918); v.36:no.11(1931)"      (Yale)
  "Partial holdings: 1892-1897; 1902-1963; Jan. 1964"        (CJH / YIVO)
  "v. 1-2 (1910-1911); v. 3-4 (1912-1913)"                   (HathiTrust)
  "Available from 01/01/2003 until 12/31/2015."              (e-access)
  "1902-12-01 – 1908-10-30"                                  (JPress)
  "1998-"                                                    (open run)
covers() reads years and volume numbers out of them and answers True (the
statement includes it), False (the statement lists years/volumes but not this
one) or None (it says nothing usable: no statement, Hebrew-calendar years only,
"4 item(s)"...). None must never be shown as "doesn't have it".

It is a reading of what the library says it has, not a guarantee: runs listed
as ranges can have gaps.
"""

import datetime
import re

from .hebdate import gregorianize

# "[Missing Volumes: 1892-1897, 1905]", "[חסר: 37-74]", "[כרכים חסרים: 12, 14]", "(lacking v.3)":
# what a library says it does NOT have -- taken out before reading what it has
MISSING = re.compile(r"[\[(]\s*(?:missing|lacking|lacks|wanting|not held|gaps?|חסר|חסרים|חסרות|כרכים חסרים|גליונות חסרים|חסרים כר)"
                     r"[^\])]*[\])]", re.I)

YEAR = re.compile(r"(?<!\d)(1[5-9]\d\d|20\d\d)(?!\d)")
VOLWORD = r"(?:v|vol|volume|bd|band|jahrg|jg|t|tom|kerekh|yarg|yorg|shanah|shenat|yahrg|rocz|r)"
VOL = re.compile(rf"(?<![a-z])({VOLWORD})\.?\s*:?\s*(\d{{1,4}})(?:\s*/\s*(\d{{1,4}}))?(?:\s*-\s*(?:{VOLWORD}\.?\s*)?(\d{{1,4}})(?!\d))?",
                 re.I)
DASH = re.compile(r"-|–|—|\buntil\b|\bto\b", re.I)


def _norm(text):
    # the tool's own date note ("… · CJH catalog export, 20 Nov 2026") is not part of the holdings
    t = gregorianize((text or "").split(" · ")[0])     # Hebrew years, 1992/3 -> Gregorian
    t = MISSING.sub(" ", t)
    t = t.replace("–", "-").replace("—", "-")
    t = re.sub(r"\bMost recent \d+ year\(s\) not available\.?", "", t, flags=re.I)
    return t


def _segments(text):
    return [s for s in re.split(r";|\|", _norm(text)) if s.strip()]


def years_held(text):
    """Set of years the statement covers, or None if it names no (Gregorian) year."""
    found, open_from = set(), []
    this_year = datetime.date.today().year
    for seg in _segments(text):
        hits = [(m.start(), m.end(), int(m.group(1))) for m in YEAR.finditer(seg)]
        if not hits:
            continue
        for i, (s, e, y) in enumerate(hits):
            found.add(y)
            if i + 1 < len(hits):
                between = seg[e:hits[i + 1][0]]
                y2 = hits[i + 1][2]
                if DASH.search(between) and y <= y2 and y2 - y < 150:
                    found.update(range(y, y2 + 1))
            else:
                after = seg[e:]
                # "1998-", "yr.1973(1973:Jan. 01)-", "Available from 2000." -> open run to today
                if re.match(r"^[^0-9]*-\s*$", after) or (re.search(r"available from", seg, re.I)
                                                         and not re.search(r"until", seg, re.I)):
                    open_from.append(y)
    for y in open_from:
        found.update(range(y, this_year + 1))
    if found:
        found -= missing_years(text)        # "1902-1987 [Missing Volumes: 1905, 1914]"
    return found or None


def missing_years(text):
    """Years a statement lists as missing ("[Missing Volumes: 1892-1897, 1905]", "[חסר: תש"ב]")."""
    from .normalize import extract_years
    t = gregorianize((text or "").split(" · ")[0])
    return set().union(*(extract_years(m.group(0)) for m in MISSING.finditer(t))) if t else set()


def volumes_held(text):
    """Set of volume numbers the statement covers, or None if it names no volume."""
    found = set()
    for seg in _segments(text):
        hits = list(VOL.finditer(seg))
        for i, m in enumerate(hits):
            a = int(m.group(2))
            b = int(m.group(4)) if m.group(4) else (int(m.group(3)) if m.group(3) else a)
            found.update(range(a, b + 1) if 0 <= b - a < 500 else {a})
            # "v.48(1944:Dec.)-v.49(1946:May)": a range spread over two volume tokens
            if i + 1 < len(hits) and not m.group(4):
                between = seg[m.end():hits[i + 1].start()]
                n = int(hits[i + 1].group(2))
                if DASH.search(between) and "," not in between and 0 < n - a < 500:
                    found.update(range(a, n + 1))
    return found or None


def covers(text, year=None, volume=None):
    """True / False / None (unknown) for the wanted year and/or volume."""
    answers = []
    if year:
        ys = years_held(text)
        if ys is not None:
            wanted = set(year) if isinstance(year, (list, tuple, set)) else {year}   # a Hebrew year spans two
            answers.append(bool(wanted & ys))
    if volume:
        vs = volumes_held(text)
        if vs is not None:
            answers.append(volume in vs)
    if not answers:
        return None
    return any(answers)
