"""Text normalization helpers shared by connectors and the matcher."""

import re
import unicodedata

try:
    from rapidfuzz import fuzz as _rf_fuzz

    def similarity(a, b):
        # Word-sorted alone misjudges a prefixed word ("ספרותי" vs "וספרותי" sorts
        # elsewhere: 70 for a one-letter difference), so take the better of both,
        # as the fallback below does.
        return max(_rf_fuzz.token_sort_ratio(a, b), _rf_fuzz.ratio(a, b))
except ImportError:
    from difflib import SequenceMatcher

    def similarity(a, b):
        sa, sb = " ".join(sorted(a.split())), " ".join(sorted(b.split()))
        ta, tb = set(a.split()), set(b.split())
        dice = (2 * len(ta & tb) / (len(ta) + len(tb))) if (ta or tb) else 0
        return max(SequenceMatcher(None, a, b).ratio(), SequenceMatcher(None, sa, sb).ratio(), dice) * 100

HEBREW_RE = re.compile(r"[֐-׿]")
# Hebrew niqqud/cantillation and the maqaf-like punctuation catalogers vary on
_HEBREW_MARKS_RE = re.compile(r"[֑-ׇ]")


def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def strip_diacritics(t):
    """Fold transliteration diacritics (ḳ, ṭ, ḥ, ẓ, ʻ, ʼ ...) to plain Latin
    so YIVO, LC and popular spellings of the same title still match."""
    t = unicodedata.normalize("NFKD", t or "")
    return "".join(ch for ch in t if not unicodedata.combining(ch))


def normalize_title(t, keep_subtitle=False):
    """Lowercase, diacritic-free, punctuation-free main title (subtitle after
    the first colon or ' / ' statement of responsibility dropped). Works for
    Hebrew script too: niqqud is removed, letters are kept. keep_subtitle
    keeps what follows a colon (only ' / ' and ' = ' still end the title)."""
    t = t or ""
    t = re.sub(r"<<[^>]*>>", "", t)     # MARC non-filing markers: "<<די >>צוקונפט"
    # A uniform-title qualifier can itself contain a colon ("Yugnṭ (New York, N.Y. : 1923)"),
    # so drop it before cutting the subtitle at the first colon.
    t = re.sub(r"\s*\([^()]*\)[\s.;,]*$", "", t.strip())
    t = re.split(r"\s[/=]\s?" if keep_subtitle else r"\s[:/=]\s?|:\s", t)[0]
    # Uniform-title qualifiers: "Yungvarg (New York, N.Y.)", "Tsukunft (Paris, France)".
    # Place is compared separately, so drop them from the title itself.
    t = re.sub(r"\s*\([^()]*\)\s*$", "", t.strip(" ./;,"))
    t = t.replace("\u05BE", " ")          # maqaf (Hebrew hyphen) separates words
    t = re.sub(r"[\u05F3\u05F4]", "", t)  # geresh / gershayim (ארה״ב)
    # Yiddish ligatures (YIVO spelling) vs. the two-letter forms most catalogs use
    t = t.replace("\u05F0", "וו").replace("\u05F1", "וי").replace("\u05F2", "יי")
    t = _HEBREW_MARKS_RE.sub("", t)
    t = strip_diacritics(t)
    # ʻayin / ʼalef transliteration marks are Unicode *letters* (Lm), so \w
    # keeps them; drop them so "ʻAm ha-Torah" == "Am ha-Torah".
    t = re.sub(r"[\u02B9-\u02BF\u02C8\u2018\u2019`']", "", t)
    t = re.sub(r"[^\w\s]", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip().lower()


# Leading articles that catalogers skip when filing (Yiddish, Hebrew, English,
# German, French, Spanish, Ladino). "ha-" / "ה" prefixes are handled too.
_ARTICLES = {"di", "der", "dos", "dem", "das", "die", "the", "a", "an", "le", "la", "les", "el", "los", "las",
             "ha", "he", "די", "דער", "דאס", "דעם"}


def strip_article(normalized):
    """'di tsukunft' -> 'tsukunft'; 'ha sofer' -> 'sofer'; 'הצופה' unchanged
    (prefixed Hebrew article can't be split safely)."""
    words = normalized.split()
    if len(words) > 1 and words[0] in _ARTICLES:
        return " ".join(words[1:])
    return normalized


# Yiddish spells its vowels with vav, yod and ayin, so a Yiddish title has no "defective"
# spelling; Hebrew titles are catalogued either way (הדואר / הדאר, תקווה / תקוה).
_YIDDISH_WORDS = {"די", "דער", "דאס", "דעם", "פון", "און", "אין", "פאר", "צו", "א", "אן", "מיט", "פאר", "פאַר", "פֿאַר"}
_YIDDISH_END = re.compile(r"(?:ער|ען|ע|קייט|קײט|שאפט|שאַפֿט)$")


def looks_yiddish(normalized):
    """A Yiddish function word, the Yiddish ligatures, or most words with Yiddish endings
    (-er, -en, -e). Doubled vav/yod alone is no sign: Hebrew writes them too (תקווה)."""
    words = (normalized or "").split()
    if any(w in _YIDDISH_WORDS for w in words) or re.search("[ײװױ]", normalized or ""):
        return True
    return len(words) >= 2 and sum(bool(_YIDDISH_END.search(w)) for w in words) * 2 > len(words)


def hebrew_defective(normalized):
    """Hebrew 'full' and 'defective' spellings to one form: in each word, drop a vav or yod
    that is neither its first nor its last letter ('הדואר' -> 'הדאר', 'תקווה' -> 'תקה',
    'עיתון' -> 'עתן'). Latin-script text is returned unchanged."""
    if not HEBREW_RE.search(normalized or ""):
        return normalized
    return " ".join(w[0] + re.sub(r"[וי]", "", w[1:-1]) + w[-1] if len(w) > 2 else w
                    for w in normalized.split())


def hebrew_spellings(normalized):
    """Search forms for a Hebrew title in full spelling: without the medial yods
    ('עיתון' -> 'עתון', doubled וו/יי made single), and without medial vavs as well
    ('הדואר' -> 'הדאר'). Only for titles of up to three words, where it pays."""
    words = normalized.split()
    if not words or len(words) > 3:
        return []
    mid = lambda w, pat: w[0] + re.sub(pat, "", w[1:-1]) + w[-1] if len(w) > 2 else w
    no_yod = " ".join(mid(w.replace("וו", "ו"), "י") for w in words)
    return list(dict.fromkeys(v for v in (no_yod, hebrew_defective(normalized)) if v != normalized))


def title_variants(*titles):
    """Distinct normalized search forms, with and without leading article -- and for a
    Hebrew title written with vav/yod, its spelling without them (catalogs use both)."""
    out = []
    for t in titles:
        nt = normalize_title(t)
        forms = [nt, strip_article(nt)]
        if HEBREW_RE.search(nt) and not looks_yiddish(nt):
            forms += hebrew_spellings(strip_article(nt))
        for v in forms:
            if v and v not in out:
                out.append(v)
    return out


def catalog_title(t):
    """Main title exactly as catalogued -- diacritics, ʻayin and hyphens kept
    ('Me-ʻet le-ʻet'), subtitle / responsibility / parallel title dropped.
    Catalog phrase searches match this far better than the simplified
    'me et le et', whose words alone hit hundreds of unrelated records."""
    t = re.sub(r"<<[^>]*>>", "", t or "")
    t = re.split(r"\s[:/=;]\s?|[:;]\s", t)[0]
    t = re.sub(r"\s*\([^()]*\)\s*$", "", t)
    t = re.sub(r"\[(microform|electronic resource)\]", "", t, flags=re.I)
    return clean(t).strip(" ./;,:")


def is_hebrew_script(t):
    return bool(HEBREW_RE.search(t or ""))


def split_title_script(title):
    """'Der ortodoks.; דער ארטאדאקס.' -> ('Der ortodoks.', 'דער ארטאדאקס.')"""
    latin, hebrew = [], []
    for w in (title or "").split():
        (hebrew if is_hebrew_script(w) else latin).append(w)
    def tidy(s):
        # drop separators orphaned by removing the other script: "Di Tsukunft = : The Future"
        s = re.sub(r"(\s*[=:;/]\s*)+(?=[=:;/]|$)", "", s)
        return re.sub(r"^\s*[=:;/.,]+\s*", "", s).strip("; ").strip()
    return tidy(" ".join(latin)), tidy(" ".join(hebrew))


# ---------------------------------------------------------------- years

YEAR_RE = re.compile(r"(?<!\d)(1[5-9]\d{2}|20[0-4]\d)(?!\d)")
YMD_RE = re.compile(r"(?<!\d)(1[5-9]\d{2}|20[0-4]\d)(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?!\d)")
# a lookahead, so chained ranges ("1997/1998-2001/2002") are each read
YEAR_RANGE_RE = re.compile(r"(?<!\d)(1[5-9]\d{2}|20[0-4]\d)(?=\s*[-–‐־/]\s*(\d{2,4})(?!\d))")


def _expand(start, end_raw):
    s = int(start)
    if len(end_raw) == 4:
        e = int(end_raw)
    else:
        e = (s // 100) * 100 + int(end_raw)
        if e < s:
            e += 100
    return s, e


def extract_years(text):
    """Every year mentioned in a free-text holdings/coverage field, with
    ranges ('1895-96', '1931-1935') expanded. Hebrew years (תשנ"ג, Kislev 753, 5753) count
    as the Gregorian years they fall in (hebdate.gregorianize)."""
    from .hebdate import gregorianize
    text = gregorianize(text or "")
    years = set()
    for m in YEAR_RANGE_RE.finditer(text or ""):
        s, e = _expand(m.group(1), m.group(2))
        if 0 <= e - s <= 150:
            years.update(range(s, e + 1))
    years.update(int(m.group(1)) for m in YEAR_RE.finditer(text or ""))
    # Compact dates (NLI writes 19530101 = 1953-01-01)
    years.update(int(m.group(1)) for m in YMD_RE.finditer(text or ""))
    return years


def year_span(years):
    if not years:
        return ""
    lo, hi = min(years), max(years)
    return str(lo) if lo == hi else f"{lo}-{hi}"


# ---------------------------------------------------------------- places

# Common variant spellings in Yiddish/Hebrew imprints -> canonical form
PLACE_ALIASES = {
    # YIVO-orthography city names (Index to Yiddish Periodicals), after _place_key
    "פילאדעלפיע": "philadelphia", "בוענאס איירעס": "buenos aires", "לאנדאן": "london", "פאריז": "paris",
    "מאנטרעאל": "montreal", "לאדזש": "lodz", "קיעוו": "kyiv", "אדעס": "odessa", "ריגע": "riga", "קאוונע": "kaunas",
    "טשערנאוויץ": "chernivtsi", "בערלין": "berlin", "קראקע": "krakow", "באסטאן": "boston", "טאראנטא": "toronto",
    "ווין": "vienna", "ביאליסטאק": "bialystok", "לאס אנדזשעלעס": "los angeles", "מעקסיקע": "mexico city",
    "יאהאנעסבורג": "johannesburg", "קישינעוו": "chisinau", "מינסק": "minsk", "כארקאוו": "kharkiv",
    "פעטערבורג": "st petersburg", "לובלין": "lublin", "דעטרויט": "detroit", "קליוולאנד": "cleveland",
    "בראנקס": "new york", "ברוקלין": "new york", "קאפנהאגן": "copenhagen", "kobenhavn": "copenhagen", "københavn": "copenhagen", "copenhagen": "copenhagen",
    "kopenhagen": "copenhagen", "האוואנע": "havana", "habana": "havana", "la habana": "havana", "havana": "havana",
    "בריסל": "brussels", "bruxelles": "brussels", "brussel": "brussels", "אקספארד": "oxford",
    "פראווידענס": "providence", "נוארק": "newark", "לאדז": "lodz", "lodz": "lodz", "łodz": "lodz", "riga": "riga", "באלטימאר": "baltimore", "מאנטעווידעא": "montevideo",
    "nyu york": "new york", "nyu-york": "new york", "n y": "new york", "ny": "new york",
    "nu york": "new york", "nyu yorḳ": "new york", "nyu yark": "new york", "nyu-yark": "new york", "nuyork": "new york", "ניויארק": "new york", "ניו יארק": "new york", "ניו-יארק": "new york",
    "shikage": "chicago", "shiḳage": "chicago", "שיקאגא": "chicago",
    "filadelfye": "philadelphia", "boston mass": "boston",
    "varshe": "warsaw", "varsha": "warsaw", "warszawa": "warsaw", "ווארשע": "warsaw",
    "vilne": "vilnius", "vilna": "vilnius", "wilno": "vilnius",
    "tel aviv yafo": "tel aviv", "tel-aviv": "tel aviv", "תל אביב": "tel aviv",
    "yerushalayim": "jerusalem", "ירושלים": "jerusalem",
    "ניו יורק": "new york", "נ י": "new york", "ני": "new york", "נוי יארק": "new york", "נויארק": "new york", "ניויארק": "new york",
    "לאנדאן": "london", "לונדון": "london", "פאריז": "paris", "פריז": "paris", "מאסקווע": "moscow",
    "ווילנע": "vilnius", "וילנא": "vilnius", "ברלין": "berlin", "מאנטרעאל": "montreal",
    "ורשה": "warsaw", "וארשא": "warsaw", "וילנה": "vilnius", "לבוב": "lviv", "למברג": "lviv", "lemberg": "lviv",
    "levov": "lviv", "lvov": "lviv", "lwow": "lviv", "lviv": "lviv", "lvuv": "lviv", "לעמבערג": "lviv",
    "קראקא": "krakow", "קרקוב": "krakow", "krakau": "krakow", "cracow": "krakow", "אודסה": "odessa",
    "odesa": "odessa", "kiev": "kyiv", "kiew": "kyiv", "kharkov": "kharkiv", "charkow": "kharkiv", "חארקאוו": "kharkiv",
    "zhitomir": "zhytomyr", "zhitomyr": "zhytomyr", "בני ברק": "bnei brak", "bene berak": "bnei brak", "bne brak": "bnei brak",
    "פרנקפורט": "frankfurt", "וינה": "vienna", "ווין": "vienna", "wien": "vienna", "ברדיטשוב": "berdychiv",
    "berdichev": "berdychiv", "berditshev": "berdychiv", "פיעטרקוב": "piotrkow", "פיוטרקוב": "piotrkow",
    # New York boroughs: catalogs give "Brooklyn" where others say New York
    "brooklyn": "new york", "bruklin": "new york", "ברוקלין": "new york", "ברוקלין נ י": "new york",
    "bronx": "new york", "בראנקס": "new york", "manhattan": "new york", "queens": "new york",
    "lik": "lyck", "lyk": "lyck", "elk": "lyck", "ełk": "lyck", "ליק": "lyck",
    "buenos ayres": "buenos aires", "montreal que": "montreal", "monreal": "montreal",
}


def _place_key(p):
    p = re.sub(r"\([^)]*\)|\[|\]", " ", clean(p))   # drop "(ארה״ב)", "(N.Y.)", brackets
    p = normalize_title(p.strip("., :;"))
    return re.sub(r"\b(n y|ny|mass|ill|pa|que|ont|d c)\b$", "", p).strip()


def normalize_place(p):
    p = _place_key(p)
    if p in PLACE_ALIASES:
        return PLACE_ALIASES[p]
    # "Liḳ East Prussia", "Vilne Lite": the city alone may be a known alias
    first = p.split(" ")[0] if p else p
    return PLACE_ALIASES.get(first, p)


def _overlap(a, b):
    return a in b or b in a or bool(set(a.split()) & set(b.split()))


def places_agree(a, b):
    """True / False, or None when either side is missing -- or when the two
    are in different scripts and the alias table can't bridge them
    (ברדיטשוב vs Berdichev), since that says nothing either way."""
    ra, rb = _place_key(a), _place_key(b)
    a, b = normalize_place(a), normalize_place(b)
    if not a or not b:
        return None
    if _overlap(a, b):
        return True
    if is_hebrew_script(ra) == is_hebrew_script(rb):
        return _overlap(ra, rb)
    if is_hebrew_script(a) != is_hebrew_script(b):
        return None
    return False
