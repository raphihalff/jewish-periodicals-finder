"""Build holdings_search/archive_yiddish.json: the periodical articles in the
Sharing is Caring Archive (archive.yiddish.nu, Raphi Halff's Omeka site),
grouped by periodical.

The archive holds articles, not runs: each item's Dublin Core "Source" names
where it came from, as free text in any script:
  די צוקונפֿט, באַנד IV, נומ׳ 5 (41), מײַ 1905, ניו יאָרק, זז׳ 40–44
  Comparative Literature, Vol. 32, No. 2 (Spring, 1980), pp. 168-183
  ניגער, שמואל. נײַע דערצײלונגען. די צוקונפֿט,  27, נומ' 8, אויגוסט 1922
This reads the periodical title, volume, issue and year out of it. Sources with
no issue marker (books, collections, letters) are left out. It is a reading of
free text, so some book chapters may slip in and some articles out.

Export the public items on the server (read-only; ~/aq.sh reads the site's
db.ini and never prints the credentials):
  ssh <server> '~/aq.sh "select i.id, replace(replace(s.text,\"\t\",\" \"),\"\n\",\" \") source,
      (select replace(text,\"\n\",\" \") from {p}element_texts t where t.record_type=\"Item\"
         and t.record_id=i.id and t.element_id=50 limit 1) title,
      (select text from {p}element_texts t where t.record_type=\"Item\" and t.record_id=i.id
         and t.element_id=40 limit 1) date
      from {p}items i join {p}element_texts s on s.record_type=\"Item\" and s.record_id=i.id
      and s.element_id=48 where i.public=1"' > cache/archive_yiddish/sources.tsv
  venv/bin/python scripts/build_archive_yiddish.py cache/archive_yiddish/sources.tsv 2026-11-23
(element 48 = Dublin Core Source, 50 = Title, 40 = Date; only public items)
and the items' geotags (Geolocation plugin), the place of publication for most articles:
  ssh <server> '~/aq.sh "select item_id, address from {p}locations"' > cache/archive_yiddish/locations.tsv
A periodical gets a place when its geotagged articles agree on one city (institutions
such as "Jewish Theological Seminary" and street addresses are not places of publication).
"""

import html
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from holdings_search.normalize import normalize_place, normalize_title, strip_article   # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "holdings_search" / "archive_yiddish.json"

ISSUE = re.compile(r"נומ[׳'′]|נומער|באַנד|באנד|העפֿט|כרך|מס[׳']|\bno\.|\bnos\.|\bvol\.|\bvol\b|\bnr\.|\bpp?\.|זז?[׳']"
                   r"|\b\d{4}-\d\d(?:-\d\d)?\b|\bmagazine\b|\bjournal\b|\breview\b|\bquarterly\b|\bmonthly\b"
                   r"|\b(?:january|february|feburary|march|april|may|june|july|august|september|october|november|december)\b"
                   r"|\b(?:spring|summer|fall|autumn|winter)\b"
                   r"|יאַנואַר|פֿעברואַר|מאַרץ|מערץ|אַפּריל|מײַ|יוני|יולי|אויגוסט|אױגוסט|סעפּטעמבער|אָקטאָבער|נאָוועמבער|נאָװעמבער|דעצעמבער",
                   re.I)
BOOKISH = re.compile(r"edited by|\beds?\.|פֿאַרלאַג|farlag|\bpress\b|library of america|געזאַמלטע|געקליבענע|זאַמלבוך"
                     r"|jubilee volume|proceedings|congress of jewish studies|archive|ארכיון|manuscript|photocopy",
                     re.I)
# "Niger, Shmuel. Naye dertseylungen. Di tsukunft, 27, ..." -> the part after "Author. Title."
AUTHOR_TITLE = re.compile(r"^([^\W\d_][^.,\d]{1,39}),\s*([^\W\d_][^.,\d]{1,39})\.\s+([^\W\d_][^.]{1,119})\.\s+(.+)$")
VOLWORD_ONLY = re.compile(r"^(?:v|vol|volume|no|nos|nr|band)$", re.I)
ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10,
         "XI": 11, "XII": 12, "XIII": 13, "XIV": 14, "XV": 15, "XX": 20, "XXV": 25, "XXVIII": 28, "XXX": 30}
VOL = re.compile(r"(?:באַנד|באנד|\bvol\.?|\bv\.)\s*([IVX]+|\d+)\b|^\s*([IVX]+|\d{1,3})\s*$", re.I)
NUM = re.compile(r"(?:נומ[׳'′]?|נומער|\bnos?\.|\bnr\.|העפֿט)\s*\[?(\d+(?:\s*[-–]\s*\d+)?)", re.I)
YEAR = re.compile(r"(?<!\d)(1[6-9]\d\d|20\d\d)(?!\d)")
NOT_A_CITY = re.compile(r"universit|seminary|museum|college|library|institute|\d", re.I)
PLACE_SHARE = 0.75          # the city at least this share of the periodical's geotagged articles


def load_places(path):
    places = {}
    if path and Path(path).exists():
        for line in Path(path).read_text("utf-8").splitlines()[1:]:
            cols = line.split("\t")
            if len(cols) >= 2 and cols[1].strip() and not NOT_A_CITY.search(cols[1]):
                places[int(cols[0])] = cols[1].strip()
    return places


def periodical_place(arts, places):
    """The city the periodical's geotagged articles agree on, or ''."""
    tagged = [places[a["item"]] for a in arts if a["item"] in places]
    if not tagged:
        return ""
    counts = {}
    for t in tagged:
        key = normalize_place(t)
        counts.setdefault(key, []).append(t)
    key, forms = max(counts.items(), key=lambda kv: len(kv[1]))
    if len(forms) / len(tagged) < PLACE_SHARE:
        return ""
    name = max(set(forms), key=forms.count).title()
    return re.sub(r"\b(Ny|Dc)\b", lambda m: m.group(1).upper(), name)      # "Flushing NY", "Washington DC"


def clean(s):
    s = html.unescape(re.sub(r"<[^>]+>", "", s or ""))
    return re.sub(r"\s+", " ", s).strip()


def split_source(src):
    """'די צוקונפֿט, באַנד IV, נומ׳ 5 (41), מײַ 1905' -> ('די צוקונפֿט', 'באַנד IV, נומ׳ 5 (41), מײַ 1905')"""
    m = AUTHOR_TITLE.match(src)
    # the author's first name is a name, not "v" or "vol" (that would be "Di tsukunft, v. 67, no. 11")
    if m and ISSUE.search(m.group(4)) and not VOLWORD_ONLY.match(m.group(2).strip()):
        src = m.group(4)
    m = re.match(r"^(.+?)(?:\s*[,:;(]\s*|\s+(?=[IVX]+\b|\d))(.*)$", src)
    title, rest = (m.group(1), m.group(2)) if m else (src, "")
    title = re.sub(r"\s+(?:vol|no|nr|v)\.?$", "", title.strip(" ."), flags=re.I).strip(" .")
    # "PMLA : Publications of the Modern Language..." / "Judaism: A Quarterly Journal..." keep the short name
    return title, rest.strip()


def detail(rest, date):
    """'באַנד IV, נומ׳ 5 (41), מײַ 1905' -> 'v.4 no.5 (1905)'; falls back to the year."""
    parts = [p.strip() for p in re.split(r",", rest)]
    vol = None
    for p in parts:
        m = VOL.search(p)
        if m:
            v = m.group(1) or m.group(2)
            vol = ROMAN.get(v.upper()) if not v.isdigit() else int(v)
            if vol:
                break
    num = NUM.search(rest)
    years = YEAR.findall(rest) or YEAR.findall(date or "")
    out = " ".join(x for x in ((f"v.{vol}" if vol else ""), (f"no.{re.sub(r'\s', '', num.group(1))}" if num else "")) if x)
    if years:
        out = f"{out} ({years[0]})" if out else years[0]
    return out


def main(src, date, locations=None):
    places = load_places(locations or Path(src).with_name("locations.tsv"))
    groups = defaultdict(list)
    kept = skipped = 0
    for line in Path(src).read_text("utf-8").splitlines()[1:]:
        cols = line.split("\t")
        if len(cols) < 2:
            continue
        item, source = cols[0], clean(cols[1])
        title_item = clean(cols[2]) if len(cols) > 2 else ""
        item_date = clean(cols[3]) if len(cols) > 3 else ""
        if not source or not ISSUE.search(source) or BOOKISH.search(source) or source.startswith("http"):
            skipped += 1
            continue
        periodical, rest = split_source(source)
        if len(periodical) < 2 or len(periodical) > 90 or periodical[0].isdigit():
            skipped += 1
            continue
        kept += 1
        groups[periodical].append({"item": int(item), "article": title_item, "issue": detail(rest, item_date),
                                   "source": source})
    # one periodical under several spellings ("די גאָלדענע קײט", "גאָלדענע קײט"): merge, keeping the commonest form
    merged = defaultdict(list)
    for name, arts in groups.items():
        merged[strip_article(normalize_title(name)) or name].append((name, arts))
    groups = {max(forms, key=lambda f: len(f[1]))[0]: [a for _, arts in forms for a in arts]
              for forms in merged.values()}
    out = []
    for name, arts in sorted(groups.items()):
        arts.sort(key=lambda a: (YEAR.findall(a["issue"]) or ["9999"])[0])
        years = sorted({int(y) for a in arts for y in YEAR.findall(a["issue"])})
        out.append({"title": name, "articles": arts, "place": periodical_place(arts, places), "years": f"{years[0]}-{years[-1]}" if len(years) > 1
                    else (str(years[0]) if years else "")})
    OUT.write_text(json.dumps({"date": date, "periodicals": out}, ensure_ascii=False, indent=1), "utf-8")
    print(f"{kept} articles in {len(out)} periodicals -> {OUT} ({skipped} sources left out); "
          f"{sum(1 for p in out if p['place'])} periodicals placed by geotags")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
