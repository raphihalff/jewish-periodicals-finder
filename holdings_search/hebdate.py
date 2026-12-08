"""Hebrew years in holdings and date statements, and in what users type.

Catalogs give Hebrew years in several forms, often with no Gregorian year beside them:
  Hebrew letters        [תשל"ז]   תש"ל-   תרפ"ד/ה   תש"ן   ה'תשנ"ג
  short numbers         v. 10 (729)   Adar 737 [February 1977]   706: num. 22   [5]707
  full numbers          5692-   bd.16(1958/59=5719)   (5734)
gregorianize() rewrites each into the Gregorian years it spans, so the existing year
readers (normalize.extract_years, coverage.years_held) understand them:
  תשנ"ג -> 1992/1993     (Hebrew year 5753 runs from autumn 1992 to autumn 1993)
  Kislev 753 -> 1992,  Nisan 753 -> 1993   (a month says which of the two)
It also completes Gregorian double years: 1992/3 -> 1992/1993.

Being free text, the risky forms are guarded:
  * Hebrew-letter years must be a well-formed number between 5500 and 5850 (1739-2090), so
    acronyms such as תנ"ך (5470) are not read as years, and a form without the ת for 400
    (שנ"ג for תשנ"ג) is read only after a month or שנת, or before לפ"ק -- otherwise it is an
    issue number (קכ"ג = 123);
  * three-digit years (600-799, the thousands left out) are read only when a month, brackets,
    "copyrighted in" or a "706:" label marks them, and only in a part of the statement with no
    Gregorian year -- otherwise they are issue or page numbers.
parse_user_year() reads what a user types in any of these forms, more freely.
"""

import re

LETTERS = {"א": 1, "ב": 2, "ג": 3, "ד": 4, "ה": 5, "ו": 6, "ז": 7, "ח": 8, "ט": 9, "י": 10, "כ": 20, "ך": 20,
           "ל": 30, "מ": 40, "ם": 40, "נ": 50, "ן": 50, "ס": 60, "ע": 70, "פ": 80, "ף": 80, "צ": 90, "ץ": 90,
           "ק": 100, "ר": 200, "ש": 300, "ת": 400}
LO, HI = 5500, 5850              # Hebrew years read from catalog text: 1739/40 - 2089/90
# months: Tishri-Tevet fall mostly in the first Gregorian year, Shevat-Elul in the second; Tevet straddles
FIRST = r"tishri|tishre|tishrei|heshvan|heshwan|cheshvan|marheshvan|kislev|kislew|תשרי|חשון|חשוון|מרחשון|כסלו|כסליו"
SECOND = (r"shevat|shvat|shebat|adar|nisan|nissan|iyar|iyyar|iyar|sivan|siwan|tamuz|tammuz|av|ab|elul|"
          r"שבט|אדר|ניסן|אייר|איר|סיון|סיוון|תמוז|אב|אלול")
STRADDLE = r"tevet|tebet|ṭevet|טבת"
MONTH = rf"(?:{FIRST}|{SECOND}|{STRADDLE})"
_DIAC = str.maketrans("ḥḤṭṬṿṾḳḲṣṢẓẒʻʼ'", "hHtTvVkKsSzZ   ")

GER = "\"״'׳”"
HEB_YEAR = re.compile(rf"(?<![א-ת{GER}])(?P<pre>ה[{GER}]\s*)?(?P<n>[א-ת]{{0,3}}[{GER}][א-ת]|[א-ת][{GER}])"
                      rf"(?P<cont>\s*/\s*(?P<next>[א-ת]))?(?![א-ת])")
SHORT = re.compile(r"(?<![\d.])(?P<pre>\[5\]\s*)?(?P<y>[67]\d\d)(?![\d])")
FULL = re.compile(r"(?<![\d])(?P<y>5[5-8]\d\d)(?![\d])")
GREG_SLASH = re.compile(r"(?<!\d)(1[5-9]\d\d|20\d\d)\s*/\s*(\d{1,2})(?!\d)")
# "1972/1973-75/76": a range end written without its century
GREG_SHORT_END = re.compile(r"(?<!\d)(1[5-9]\d\d|20\d\d)(/\d{4})?(\s*[-–]\s*)(\d\d)(?:/(\d\d))?(?![\d/])")
GREG = re.compile(r"(?<!\d)(1[5-9]\d\d|20[0-4]\d)(?!\d)")
NUMBER_WORD = re.compile(r"(?:מס|חוב|גל|גיל|גליון|נומ|כר|כרך|עמ|עמוד|דף|סי|סימן|פרק|חלק|no|nr|v|vol|p|pp)\W{0,3}$", re.I)


def letters_value(s):
    """'תשנ"ג' -> 753; None unless the letters form a proper Hebrew numeral (hundreds, tens, units)."""
    s = re.sub(rf"[{GER}\s]", "", s)
    if not s or any(c not in LETTERS for c in s):
        return None
    vals = [LETTERS[c] for c in s]
    # descending order, except טו/טז for 15/16; at most two ת (800)
    for a, b in zip(vals, vals[1:]):
        if b > a and not (a == 9 and b in (6, 7)):
            return None
    return sum(vals)


def to_gregorian(heb, month=""):
    """5753 -> (1992, 1993); with a month, the one Gregorian year it falls in."""
    m = (month or "").lower().translate(_DIAC).replace(" ", "")
    if m and re.fullmatch(FIRST, m):
        return (heb - 3761,)
    if m and re.fullmatch(SECOND, m):
        return (heb - 3760,)
    return (heb - 3761, heb - 3760)


def _fmt(years):
    return "/".join(str(y) for y in years)


def _month_before(text, start):
    m = re.search(rf"({MONTH})\W{{0,3}}(?:\d{{1,2}}\W{{0,3}})?$", text[max(0, start - 20):start].translate(_DIAC), re.I)
    return m.group(1) if m else ""


def _slash(m):
    """1992/3 -> 1992/1993, 1958/59 -> 1958/1959 (left alone when it can't be the next year)."""
    y, tail = int(m.group(1)), m.group(2)
    nxt = y // 10 * 10 + int(tail) if len(tail) == 1 else y // 100 * 100 + int(tail)
    if 0 < nxt - y <= 2:
        return f"{y}/{nxt}"
    return f"{y}-{nxt}" if 2 < nxt - y <= 30 else m.group(0)       # "1973/82": a span (cumulative index)


def _short_end(m):
    y = int(m.group(1))
    a = y // 100 * 100 + int(m.group(4))
    if a <= y:
        return m.group(0)
    end = f"{a}/{a + 1}" if m.group(5) and int(m.group(5)) == (a + 1) % 100 else str(a)
    return f"{m.group(1)}{m.group(2) or ''}{m.group(3)}{end}"


def gregorianize(text):
    """The statement with every Hebrew year it gives rewritten as Gregorian year(s)."""
    if not text:
        return text or ""
    text = GREG_SLASH.sub(_slash, text)
    text = GREG_SHORT_END.sub(_short_end, text)
    out = []
    for seg in re.split(r"(;)", text):
        out.append(seg if seg == ";" else _segment(seg))
    return "".join(out)


def _segment(seg):
    has_greg = bool(GREG.search(seg))

    def heb_letters(m):
        v = letters_value(m.group("n"))
        if v is None:
            return m.group(0)
        before = seg[max(0, m.start() - 8):m.start()]
        if v < 400:
            # the ת left out (שנ"ג for תשנ"ג): only where it is plainly a date
            marked = _month_before(seg, m.start()) or re.search(r"שנת\s*$", before) \
                or re.match(r"\s*לפ[\"״]?ק", seg[m.end():])
            if not marked or NUMBER_WORD.search(before):
                return m.group(0)
            v += 400
        heb = 5000 + v
        if not LO <= heb <= HI:
            return m.group(0)
        month = _month_before(seg, m.start())
        res = _fmt(to_gregorian(heb, month))
        if m.group("cont"):                         # תרפ"ד/ה: the next year by its last letter
            nxt = LETTERS.get(m.group("next"))
            if nxt and nxt < 10 and heb % 10 < nxt:
                res = f"{to_gregorian(heb)[0]}-{to_gregorian(heb - heb % 10 + nxt)[1]}"
        return res

    seg = HEB_YEAR.sub(heb_letters, seg)

    def full(m):
        if NUMBER_WORD.search(seg[max(0, m.start() - 6):m.start()]):
            return m.group(0)
        return _fmt(to_gregorian(int(m.group("y")), _month_before(seg, m.start())))

    seg = FULL.sub(full, seg)
    if has_greg:
        return seg                                  # short forms only where no Gregorian year is given

    def short(m):
        y, s, e = int(m.group("y")), m.start(), m.end()
        before, after = seg[max(0, s - 16):s], seg[e:e + 3]
        if NUMBER_WORD.search(before):
            return m.group(0)
        month = _month_before(seg, s)
        marked = (m.group("pre") or month or re.search(r"copyrighted in\s*$", before, re.I)
                  or re.match(r"\s*:", after) and re.match(r"^\s*$", seg[:s])          # CJH "706: num. 22"
                  or re.search(r"\(\s*$", before) and re.match(r"\s*[)\-–]", after)    # "(729)", "(711-712)"
                  or re.search(r"\(\s*[67]\d\d\s*[-–]\s*$", before))
        if not marked:
            return m.group(0)
        return _fmt(to_gregorian(5000 + y, month))

    return SHORT.sub(short, seg)


def parse_user_year(s):
    """What someone typed as a year: '1992', 'תשנ"ג', 'שנ"ג', '5753', '753' -> Gregorian years, or set()."""
    s = (s or "").strip()
    if not s:
        return set()
    m = re.fullmatch(r"(1[5-9]\d\d|20\d\d)", s)
    if m:
        return {int(s)}
    m = re.fullmatch(r"5?([4-9]\d\d)", s) if re.fullmatch(r"\d{3,4}", s) else None
    if m and (len(s) == 3 or s.startswith("5")):
        return set(to_gregorian(5000 + int(m.group(1))))
    s2 = re.sub(r"^ה[\"״'׳]\s*", "", s)
    v = letters_value(s2)
    if v:
        if v < 400:
            v += 400
        return set(to_gregorian(5000 + v))
    return set()
