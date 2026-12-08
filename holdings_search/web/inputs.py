"""Read an uploaded title list (CSV, TSV or Excel) into Queries.

Column names are matched loosely, so a list exported from a catalog, a
spreadsheet someone typed, or this project's own workbook all work. Only a
title (in either script) is required; everything else improves matching --
see the input guide (/guide).
"""

import csv
import io
import re

from ..models import Query
from ..hebdate import parse_user_year
from ..normalize import extract_years, is_hebrew_script, split_title_script

MAX_ROWS = 300

# normalized header -> field
SYNONYMS = {
    "title": ["title", "title romanized", "romanized title", "transliterated title", "title latin", "main title"],
    "title_original": ["title hebrew script", "hebrew title", "title hebrew", "yiddish title", "original title",
                       "title original", "title_hebrew_script", "vernacular title", "alternate graphic representation",
                       "original script title", "title in original script"],
    "other_titles": ["other titles", "other title", "variant titles", "variant title", "alternate titles",
                     "alternative titles", "also known as", "former title", "later title"],
    "place": ["place", "place of publication", "publication place", "city"],
    "dates": ["dates", "dates published", "date", "publication dates", "years", "run"],
    "start_year": ["start year", "first year", "from", "start"],
    "end_year": ["end year", "last year", "to", "end"],
    "oclc": ["oclc", "oclc number", "oclc no", "worldcat number"],
    "issn": ["issn"],
    "lccn": ["lccn", "lc control number"],
    "mms_id": ["mms id", "mms", "mms_id", "record id", "local id", "id"],
    "holdings": ["holdings", "our holdings", "my holdings", "your holdings", "library holdings", "local holdings",
                 "summary holdings", "holdings statement", "held", "years held", "held years", "volumes held",
                 "we hold", "have"],
}


def _norm(h):
    return re.sub(r"[^a-z_ ]+", " ", (h or "").lower()).strip().replace("  ", " ")


def _field_map(headers):
    found = {}
    norm = {h: re.sub(r"\s+", " ", _norm(h)) for h in headers}
    for field, names in SYNONYMS.items():
        for h, n in norm.items():
            if h not in found.values() and (n in names or n.replace("_", " ") in names):
                found[field] = h
                break
    return found


def _rows_from_upload(filename, data: bytes):
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb[wb.sheetnames[0]]
        rows = [[("" if v is None else str(v)) for v in r] for r in ws.iter_rows(values_only=True)]
        # skip title rows above the real header (e.g. this project's workbook)
        for i, r in enumerate(rows[:10]):
            if _field_map(r).get("title") or _field_map(r).get("title_original"):
                return rows[i], rows[i + 1:]
        return rows[0], rows[1:]
    text = data.decode("utf-8-sig", errors="replace")
    dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;") if text.strip() else csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    return (rows[0], rows[1:]) if rows else ([], [])


def _year(v, last=False):
    """A start or end year: '1918', or a Hebrew year ('תרע"ח', '5678', '678') -> its first (or last) Gregorian year."""
    ys = parse_user_year(v) or extract_years(v or "")
    return (max(ys) if last else min(ys)) if ys else None


def parse_upload(filename, data: bytes):
    """-> (queries, warnings). Each Query.ref is the 1-based row number."""
    header, body = _rows_from_upload(filename, data)
    fmap = _field_map(header)
    warnings = []
    if "title" not in fmap and "title_original" not in fmap:
        if header and not body:
            raise ValueError("The file has a header row but no titles.")
        # header-less single column of titles
        body = [header] + body
        fmap = {"title": 0}
        header = list(range(len(header)))
        warnings.append("No 'title' column found -- treated the first column as titles.")
    col = {f: (header.index(h) if not isinstance(h, int) else h) for f, h in fmap.items()}
    queries = []
    for n, row in enumerate(body, 2):
        get = lambda f: row[col[f]].strip() if f in col and col[f] < len(row) and row[col[f]] else ""
        q = query_from_fields(get("title"), get("title_original"), place=get("place"), dates=get("dates"),
                              start=get("start_year"), end=get("end_year"), oclc=get("oclc"), issn=get("issn"),
                              lccn=get("lccn"), other_titles=get("other_titles"), ref=str(n),
                              holdings=get("holdings"))
        if q is None:
            continue
        queries.append(q)
        if len(queries) >= MAX_ROWS:
            warnings.append(f"Only the first {MAX_ROWS} titles are searched; split a longer list into parts.")
            break
    used = ", ".join(f"{f} ← '{header[c] if not isinstance(header[c], int) else 'column ' + str(c + 1)}'"
                     for f, c in col.items())
    warnings.insert(0, f"Columns used: {used}.")
    if "title_original" not in col:
        warnings.append("No Hebrew-script title column: Hebrew-script sources (NLI, Otzar HaHochma, the Historical Jewish "
                        "Press, the Index to Yiddish Periodicals, Europeana) will find less.")
    if "place" not in col:
        warnings.append("No place column: matches on short or common titles can't be confirmed without the place of "
                        "publication, so more of them will show as unconfirmed.")
    return queries, warnings


def query_from_fields(title="", title_original="", place="", dates="", start="", end="", oclc="", issn="",
                      lccn="", ref="", other_titles="", single_year_is_held=False, holdings=""):
    title, title_original = (title or "").strip(), (title_original or "").strip()
    if title and title_original and is_hebrew_script(title) and not is_hebrew_script(title_original):
        title, title_original = title_original, title      # columns swapped
    if title and not title_original and is_hebrew_script(title):
        latin, heb = split_title_script(title)
        title, title_original = latin, heb or title
    if not title and not title_original:
        return None
    years = sorted(parse_user_year(dates) or extract_years(dates or ""))
    held = set()
    # The search form's "Years" box: one bare year ("1930") means "published that year",
    # not "began in 1930" -- otherwise a periodical that began in 1892 looks like a
    # different one. "1930-", "1930-1935" still give the run.
    if (single_year_is_held and (len(years) == 1 or parse_user_year(dates)) and not start and not end
            and not re.search(r"\d{4}\s*[-–—]|[-–—]\s*\d{4}", dates or "")):
        held, years = set(years), []
    start_y = _year(start) or (years[0] if years else None)
    end_y = _year(end, last=True) or (years[-1] if len(years) > 1 else None)
    oclc = re.sub(r"\D", "", oclc or "")
    others = [t.strip() for t in re.split(r"\s*[|;]\s*", other_titles or "") if t.strip()]
    return Query(title=title, title_original=title_original, place=(place or "").strip(), start_year=start_y,
                 end_year=end_y, held_years=held, oclc=oclc, issn=(issn or "").strip(), lccn=(lccn or "").strip(), ref=ref,
                 other_titles=others, holdings=(holdings or "").strip())
