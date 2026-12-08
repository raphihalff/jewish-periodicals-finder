"""Index to Yiddish Periodicals (yiddish-periodicals.co.il): about 1,000 Yiddish
periodicals indexed article by article, about 380 of them with links to scans
elsewhere (HathiTrust, NLI, the Internet Archive...) and a note of how many
issues those cover.

The index's article records live in NLI's catalog, which blocks automated
access, so titles are matched against a local file built from the index's
published list of periodicals and their pages (scripts/build_iyp_index.py ->
holdings_search/iyp_titles.json). Titles there are in YIVO-standard Yiddish
spelling only, so only the Hebrew-script form of a query title can match.

Each scan link becomes its own digital hit, named by the site that holds it
("HathiTrust", "NLI"...), so the result shows where to read the periodical.
A periodical indexed without links gives no hit: an index is not a copy.
"""

import json
import re
import threading
from pathlib import Path

from ..models import DigitalStatus, Hit, Query
from ..normalize import is_hebrew_script, normalize_place, normalize_title, places_agree, similarity
from ..offline import offline
from .base import Connector, file_date

INDEX = Path(__file__).resolve().parent.parent / "iyp_titles.json"
MIN_CANDIDATE = 75
MAX_TITLES = 4

HOSTS = {"hathitrust.org": "HathiTrust", "archive.org": "Internet Archive", "nli.org.il": "NLI",
         "yiddishbookcenter.org": "Yiddish Book Center", "polona.pl": "Polona", "uni-frankfurt.de": "Compact Memory",
         "books.google": "Google Books", "hebrewbooks.org": "HebrewBooks", "otzar.org": "Otzar HaHochma",
         "jpress": "JPress (NLI Historical Jewish Press)", "onb.ac.at": "ANNO (Austrian National Library)",
         "difmoe.eu": "DiFMOE", "yivo.org": "YIVO", "cjh.org": "Center for Jewish History",
         "e-bcpw": "Polish digital libraries", "rcin.org.pl": "RCIN", "lnb.lv": "Latvian National Library",
         "epaveldas.lt": "epaveldas (Lithuania)", "cbj.jhi.pl": "Central Jewish Library (Warsaw)",
         "libraria.ua": "Libraria (Ukraine)", "crispa.uw.edu.pl": "CRISPA (Univ. of Warsaw)",
         "urn.fi": "National Library of Finland", "kansalliskirjasto.fi": "National Library of Finland",
         "nlr.ru": "National Library of Russia", "ufdc.ufl.edu": "Univ. of Florida Digital Collections",
         "jbc.bj.uj.edu.pl": "Jagiellonian Digital Library", "nasledie-eao.ru": "Nasledie EAO (Birobidzhan)",
         "purl.stanford.edu": "Stanford Digital Repository", "gallica.bnf.fr": "Gallica (BnF)",
         "kb.dk": "Royal Danish Library", "digital.library.cornell.edu": "Cornell Digital Collections",
         "drive.google.com": "Google Drive", "rachelnet.net": "RAMBI / Rachel Network"}


def platform(host, url=""):
    for k, v in HOSTS.items():
        if k in host:
            return "JPress (NLI Historical Jewish Press)" if v == "NLI" and "newspapers" in url else v
    return host


# the index's coverage notes, in Yiddish -> English (longest phrases first)
COVERAGE = [("די גאַנצע אויסגאַבע", "whole publication"), ("גאַנצע אויסגאַבע", "whole publication"),
            ("כּמעט אַלע נומערן", "almost all issues"), ("זייער אַ סך נומערן", "very many issues"),
("אַלע אינדעקסירטע נומערן", "all indexed issues"), ("ביידע נומערן", "both issues"),
            ("גאַנצער נומער", "whole issue"), ("גאַנצע העפֿט", "whole booklet"),
            ("גאַנצע זאַמלונג", "whole collection"), ("עטלעכע נומערן", "several issues"), ("טייל נומערן", "some issues"),
            ("העפֿטן", "booklets"), ("העפֿט", "booklet"), ("אַחוץ", "except"), ("פֿון", "from"), ("און", "and"),
            ("נומערן", "issues"), ("נומער", "issue"), ("אַלע", "all"), ("נאָר", "only"), ("צווישן", "between"),
            ("ערשטער", "first"), ("צווייטער", "second"), ("דריטער", "third"), ("פֿערטער", "fourth"), ("צוויי", "two"),
            ("דרײַ", "three"), ("פֿיר", "four"), ("פֿינף", "five"), ("אַ סך", "many"), ("טייל", "some"), ("אַ סך נומערן", "many issues"), ("אַלע נומערן", "all issues"), ("גאַנצער באַנד", "whole volume"),
            ("איבערדרוק", "reprint"), ("באַנד", "vol."), ("נומ'", "no."), ("ב'", "vol."), ("ביז", "to"),
            ("יאַנואַר", "Jan."), ("פֿעברואַר", "Feb."), ("מאַרץ", "Mar."), ("אַפּריל", "Apr."), ("מײַ", "May"),
            ("יוני", "June"), ("יולי", "July"), ("אויגוסט", "Aug."), ("סעפּטעמבער", "Sept."), ("אָקטאָבער", "Oct."),
            ("נאָוועמבער", "Nov."), ("דעצעמבער", "Dec."), ("וואַרשע", "Warsaw"), ("ניו־יאָרק", "New York"),
            ("ווילנע", "Vilna")]


def coverage_en(s):
    for yi, en in sorted(COVERAGE, key=lambda p: -len(p[0])):
        s = s.replace(yi, en)
    return s


def _years(s):
    ys = [int(y) for y in re.findall(r"1[5-9]\d\d|20\d\d", s or "")]
    if not ys:
        return set()
    lo, hi = min(ys), max(ys)
    return set(range(lo, hi + 1)) if hi - lo < 200 else set()


class IYP(Connector):
    id = "iyp"
    name = "Index to Yiddish Periodicals"
    kind = "digital"
    homepage = "https://yiddish-periodicals.co.il"

    def __init__(self):
        self._rows, self._lock = None, threading.Lock()

    def available(self):
        return INDEX.exists()

    def snapshot(self):
        d = file_date(INDEX)
        return ("Index to Yiddish Periodicals list", d) if d else None

    def _load(self):
        with self._lock:
            if self._rows is None:
                rows = [r for r in json.loads(INDEX.read_text("utf-8")) if r.get("links")]
                self._rows = [(r, normalize_title(r["title"])) for r in rows]
            return self._rows

    def search(self, query: Query) -> list[Hit]:
        wanted = [normalize_title(t) for t in query.all_titles() if t and is_hebrew_script(t)]
        wanted = [w for w in wanted if w]
        if not wanted:
            return []
        scored = []
        for r, nt in self._load():
            best = max(similarity(q, nt) for q in wanted)
            # the index gives the bare title ("דער פֿרײַנד"); catalogs add the subtitle
            if any((q + " ").startswith(nt + " ") for q in wanted):
                best = max(best, 90)
            if best >= MIN_CANDIDATE:
                scored.append((best, r))
        scored.sort(key=lambda x: -x[0])
        hits = []
        for _, r in scored[:MAX_TITLES]:
            hits.extend(self._hits(r, query.place))
        return hits

    def _hits(self, r, qplace):
        # "פּעטערבורג – וואַרשע": a periodical that moved; report the city that agrees, if any
        parts = [p.strip() for p in re.split(r"\s+[–-]\s+", r.get("place", "")) if p.strip() and "נישט" not in p]
        place = next((p for p in parts if qplace and places_agree(qplace, p)), parts[0] if parts else "")
        # the list shows only the first year for some runs (In zikh, 1920-1940: "1920"); the page's
        # first/last issue dates and the issues published give the whole span
        years = _years(" ".join(r.get(k) or "" for k in ("years", "first_last", "issues")))
        out = []
        for ln in r["links"]:
            name = platform(ln["host"], ln["url"])
            coverage = coverage_en(ln.get("coverage") or "")
            off = offline(ln["host"])
            if off:
                name, coverage = off[0], "; ".join(x for x in (coverage, off[1]) if x)
            out.append(Hit(
                source=self.id, institution=self.name, title=r["title"], title_original=r["title"], place=place,
                dates=f"{min(years)}–{max(years)}" if len(years) > 1 else r.get("years", ""), years=years, location=name,
                holdings=coverage,       # the date note ("Index to Yiddish Periodicals list, …") names the source
                physical=False, digital=DigitalStatus.ONSITE_ONLY if off else DigitalStatus.OPEN,
                url=ln["url"], record_id=r["slug"],
                record_type="periodical",
                raw={"index_page": r["url"], "entries": r.get("entries", ""), "pub_start": min(years) if years else ""}))
        return out
