"""Z39.50 catalogs via YAZ's `zoomsh` (brew install yaz / apt install
yaz). Z39.50 is the protocol nearly every library catalog speaks, including
ones outside WorldCat; LibraryThing uses it for most of its sources.

Records are requested in the OPAC syntax where the server supports it,
which wraps the MARC bib record together with holdings (location, call
number, and often volume/year-level items) -- exactly what run comparison
needs. Servers without OPAC support fall back to plain MARC.

Searches use Bib-1 attributes: 1=4 title, 1=8 ISSN, 1=1211 OCLC number.
Many servers only index romanized titles (Columbia/FOLIO, for instance,
finds nothing for Hebrew-script queries), so the original-script title is
tried last.
"""

import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

from ..http import ResponseCache, cache
from ..marc import NS, MarcRecord
from ..models import DigitalStatus, Hit, Query
from ..normalize import clean, extract_years, is_hebrew_script, title_variants
from .base import WILD_MAX, Connector, merge_hits, scan_link_hits, wildcard_variants

RECORD_RE = re.compile(r"<opacRecord>.*?</opacRecord>|<record xmlns=\"http://www\.loc\.gov/MARC21/slim\">.*?</record>",
                       re.S)
HITS_RE = re.compile(r": (\d+) hits")
ERROR_RE = re.compile(r"error: ([^\n]+)")


class Z3950Error(RuntimeError):
    pass


def _pqf_term(s):
    return '"' + s.replace('"', " ").replace("\\", " ") + '"'


class Z3950(Connector):
    kind = "physical"

    def __init__(self, id, name, target, lat=None, lon=None, opac=True, max_records=10,
                 hebrew_index=True, timeout=20, link_template="", record_syntax=""):
        self.id, self.name, self.target = id, name, target
        self.lat, self.lon = lat, lon
        self.opac = opac
        self.max_records = max_records
        self.hebrew_index = hebrew_index
        self.timeout = timeout
        self.link_template = link_template      # "https://clio.columbia.edu/catalog/{id}" or "...{lccn}"
        self.record_syntax = record_syntax      # e.g. "usmarc" for servers that default to plain text (OPALS)

    def available(self):
        return bool(shutil.which("zoomsh"))

    # ------------------------------------------------------------ search

    def search(self, query: Query) -> list[Hit]:
        ids = []
        if query.oclc:
            ids.append(f"@attr 1=1211 {query.oclc}")
        if query.issn:
            ids.append(f"@attr 1=8 {query.issn}")
        for pqf in ids:
            hits = self.search_pqf(pqf)
            if hits:
                return hits
        titles = [t for t in query.all_titles() if self.hebrew_index or not is_hebrew_script(t)]
        hits = merge_hits(self.search_pqf(f"@attr 1=4 {_pqf_term(v)}") for v in title_variants(*titles))
        if not hits:
            hits = self._wildcard(titles)
        return hits

    def _wildcard(self, titles):
        """Same last resort as the Alma connector: every word kept, one cut to its first
        letters with right truncation (Bib-1 4=1 phrase, 5=1); skipped when it returns nothing or more
        than WILD_MAX records. Hits are flagged "wildcard"."""
        out = []
        for form in wildcard_variants(titles):
            # LOC and EBSCO truncate a phrase, not a single word inside an AND: the words up to
            # and including the shortened one form a right-truncated phrase ("nyu yorker vokh…"),
            # any words after it are added as plain title words.
            words = form.split()
            i = next(k for k, w in enumerate(words) if w.endswith("*"))
            phrase = " ".join(words[:i] + [words[i][:-1]])
            terms = [f"@attr 1=4 @attr 4=1 @attr 5=1 {_pqf_term(phrase)}"] + \
                    [f"@attr 1=4 {_pqf_term(w)}" for w in words[i + 1:]]
            pqf = terms[0]
            for t in terms[1:]:
                pqf = f"@and {pqf} {t}"
            try:
                key = ResponseCache.make_key(self.id, self.target, {"pqf": pqf, "opac": self.opac, "n": self.max_records})
                raw = cache().get(key, 30)
                if raw is None:
                    raw = self._run(pqf)
                    cache().put(key, self.id, raw)
            except Z3950Error:
                continue                          # a server that doesn't support truncation: skip
            m = HITS_RE.search(raw)
            total = int(m.group(1)) if m and m.group(1).isdigit() else 0
            if 0 < total <= WILD_MAX:
                for h in self.parse(raw):
                    h.flags = list(h.flags or []) + ["wildcard"]
                    h.raw["wildcard_query"] = form
                    out.append(h)
        return merge_hits([out])

    def search_pqf(self, pqf):
        key = ResponseCache.make_key(self.id, self.target, {"pqf": pqf, "opac": self.opac, "n": self.max_records})
        out = cache().get(key, 30)
        if out is None:
            out = self._run(pqf)
            cache().put(key, self.id, out)
        return self.parse(out)

    def _run(self, pqf):
        cmds = [f"set timeout {self.timeout}"]
        if self.opac:
            cmds.append("set preferredRecordSyntax opac")
        elif self.record_syntax:
            cmds.append(f"set preferredRecordSyntax {self.record_syntax}")
        cmds += [f"connect {self.target}", f"search {pqf}", f"show 0 {self.max_records} xml", "quit"]
        try:
            p = subprocess.run(["zoomsh", *cmds], capture_output=True, text=True, timeout=self.timeout * 3)
        except subprocess.TimeoutExpired:
            raise Z3950Error(f"{self.id}: timeout") from None
        out = p.stdout + p.stderr
        err = ERROR_RE.search(out)
        if err and not HITS_RE.search(out):
            raise Z3950Error(f"{self.id}: {err.group(1)[:120]}")
        return out

    # ------------------------------------------------------------ parsing

    def parse(self, out):
        hits = []
        for chunk in RECORD_RE.findall(out):
            try:
                root = ET.fromstring(chunk)
            except ET.ParseError:
                continue
            rec = root if root.tag.endswith("record") else root.find(".//marc:record", NS)
            if rec is None:
                continue
            m = MarcRecord(rec)
            common = dict(source=self.id, institution=self.name, **m.bib())
            url = ""
            if self.link_template and ("{lccn}" not in self.link_template or common.get("lccn")):
                url = self.link_template.format(id=common["record_id"], lccn=common.get("lccn", ""))
            holdings = root.findall(".//holding") if root.tag == "opacRecord" else []
            for h in holdings:
                items = [clean(e.text or "") for e in h.iter("enumAndChron") if (e.text or "").strip()]
                summary = "; ".join(items)
                location = " / ".join(x for x in (clean(h.findtext("localLocation") or ""),
                                                  clean(h.findtext("shelvingLocation") or "")) if x)
                hits.append(Hit(**common, physical=True, digital=DigitalStatus.NOT_DIGITAL,
                                location=location, call_number=clean(h.findtext("callNumber") or ""),
                                holdings=summary, years=extract_years(summary), url=url))
            # no OPAC holdings: holdings in the record's own 852 fields (OPALS and others)
            f852 = [] if holdings else [df for df in m.fields if df.get("tag") == "852"]
            for df in f852:
                sd = {sf.get("code"): clean(sf.text or "") for sf in df.iterfind("marc:subfield", NS)}
                call = " ".join(x for x in (sd.get("h", ""), sd.get("i", "")) if x)
                hits.append(Hit(**common, physical=True, digital=DigitalStatus.NOT_DIGITAL,
                                location=sd.get("c") or sd.get("b", ""), call_number=call,
                                holdings=sd.get("z", ""), url=url))
            hits += scan_link_hits(m, common, url)
            if not holdings and not f852:
                hits.append(Hit(**common, physical=True, url=url,
                                flags=[] if root.tag == "opacRecord" else ["no_holdings_data"]))
        return hits
