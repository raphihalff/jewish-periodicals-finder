"""MARCXML bibliographic parsing shared by every MARC-based connector
(Alma SRU, Z39.50, ...). Returns plain dicts so each connector can attach
its own holdings."""

import re

from .normalize import clean, is_hebrew_script, split_title_script

MARC_NS = "http://www.loc.gov/MARC21/slim"
NS = {"marc": MARC_NS}
OCLC_RE = re.compile(r"\(OCoLC\)\D*(\d+)")
# Free scan platforms a catalog record may link to (MARC 856): host fragment -> name
OPEN_SCAN_HOSTS = {"ufdc.ufl.edu": "Univ. of Florida Digital Collections", "dloc.com": "Digital Library of the Caribbean",
                   "archive.org": "Internet Archive", "hathitrust.org": "HathiTrust", "hdl.handle.net/2027/": "HathiTrust",
                   "hebrewbooks.org": "HebrewBooks.org", "gallica.bnf.fr": "Gallica (BnF)",
                   "sammlungen.ub.uni-frankfurt.de": "Compact Memory", "compactmemory.de": "Compact Memory",
                   "polona.pl": "Polona", "digipres.cjh.org": "Center for Jewish History",
                   "digital.cjh.org": "Center for Jewish History", "onlinebooks.library.upenn.edu": "The Online Books Page",
                   "chroniclingamerica.loc.gov": "Library of Congress (Chronicling America)",
                   "congressforjewishculture.org": "Congress for Jewish Culture"}


class MarcRecord:
    def __init__(self, rec):
        self.rec = rec
        self.control = {c.get("tag"): c.text or "" for c in rec.iterfind("marc:controlfield", NS)}
        self.fields = list(rec.iterfind("marc:datafield", NS))
        self.leader = rec.findtext("marc:leader", "", NS) or ""

    @staticmethod
    def subs(df, codes=None):
        return [s.text or "" for s in df.iterfind("marc:subfield", NS)
                if codes is None or s.get("code") in codes]

    @staticmethod
    def subdict(df):
        return {s.get("code"): s.text or "" for s in df.iterfind("marc:subfield", NS)}

    def tagged(self, tag):
        return [df for df in self.fields if df.get("tag") == tag]

    def first(self, tag, codes):
        for df in self.tagged(tag):
            return clean(" ".join(self.subs(df, codes)))
        return ""

    def linked_880(self, tag, codes):
        for df in self.tagged("880"):
            link = next((s.text or "" for s in df.iterfind("marc:subfield", NS) if s.get("code") == "6"), "")
            if link.startswith(tag):
                return clean(" ".join(self.subs(df, codes)))
        return ""

    def oclc(self):
        for df in self.tagged("035"):
            m = OCLC_RE.search(" ".join(self.subs(df, "a")))
            if m:
                return m.group(1)
        return ""

    def open_scan_links(self):
        """[(platform, url, label)] for 856 links to known free scan platforms; label is the
        volume or note ($3, else $y/$z), e.g. ('Internet Archive', 'http://archive.org/…', 'v.5')."""
        out = []
        for df in self.tagged("856"):
            sd = self.subdict(df)
            u = sd.get("u", "")
            name = next((v for k, v in OPEN_SCAN_HOSTS.items() if k in u), None)
            if name:
                out.append((name, u, clean(sd.get("3", ""))))
        return out

    def bib(self):
        """Fields every Hit built from this record shares."""
        title = self.first("245", "abnp").rstrip(" /:;,.")
        title_orig = self.linked_880("245", "abnp").rstrip(" /:;,.")
        if not title_orig and is_hebrew_script(title):
            # Hebrew-only 245 -> original-script title; a mixed 245 such as
            # "Di Tsukunft = צוקונפט : The Future" (JTS) -> split into both
            latin, hebrew = split_title_script(title)
            title, title_orig = (latin, hebrew) if re.search(r"[A-Za-z]{3}", latin) else ("", title)
        f008 = self.control.get("008", "")
        date1, date2 = f008[7:11], f008[11:15]
        dates = self.first("362", "a") or self.first("264", "c") or self.first("260", "c")
        return dict(
            title=title, title_original=title_orig,
            place=(self.first("264", "a") or self.first("260", "a")).rstrip(" :;,[]"),
            dates=dates or "-".join(d for d in (date1, date2) if d.strip("u ")),
            oclc=self.oclc(), issn=self.first("022", "a"), record_id=self.control.get("001", ""),
            lccn=re.sub(r"\s+", "", self.first("010", "a").split("/")[0]),
            record_type="serial" if len(self.leader) > 7 and self.leader[7] in "si" else "monograph",
            raw={"date1": date1, "date2": date2,
                 "subjects": [clean(" ".join(self.subs(df, "axyzv")))
                              for df in self.fields if df.get("tag") in ("650", "651", "610")]},
        )
