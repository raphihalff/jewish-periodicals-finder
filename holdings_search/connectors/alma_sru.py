"""Ex Libris Alma public SRU endpoint -- one connector class, any Alma
library that has public SRU enabled (no API key needed).

Records come back as MARCXML with Alma's `AVA` (available physical
inventory) and `AVE` (electronic) enrichment fields, so one call gives us
the bib data *and* the library's holdings.

Docs: https://developers.exlibrisgroup.com/alma/integrations/sru/
"""

import re
import xml.etree.ElementTree as ET

from ..http import fetch
from ..models import DigitalStatus, Hit, Query
from ..marc import NS, OPEN_SCAN_HOSTS, MarcRecord
from ..normalize import catalog_title, extract_years, title_variants
from .base import WILD_MAX, Connector, merge_hits, scan_link_hits, wildcard_variants


# Digital platforms named in AVE collection names or public notes (NLI writes
# these in Hebrew: "באתר היברובוקס הקש כאן [חינם]" = "on the HebrewBooks site").
E_PLATFORMS = [
    ("HebrewBooks.org", re.compile(r"hebrew\s*books|היברו\s*בוקס", re.I)),
    ("Otzar HaHochma", re.compile(r"otzar\s*ha\s*-?\s*hochma|אוצר\s+החכמה", re.I)),
    ("Internet Archive", re.compile(r"internet archive|archive\.org|ארכיון האינטרנט", re.I)),
    ("Google Books", re.compile(r"google books|גוגל ספרים|גוגל בוקס", re.I)),
    ("HathiTrust", re.compile(r"hathi", re.I)),
    ("Historical Jewish Press (JPress)", re.compile(r"jpress|historical jewish press|עיתונות יהודית היסטורית", re.I)),
    ("Compact Memory", re.compile(r"compact\s*memory", re.I)),
    ("Lubavitch Library", re.compile(r"ליובאוויטש|lubavitch", re.I)),
    ("NLI free Hebrew serials (SHEF)", re.compile(r"\bSHEF\b|free hebrew electronic serials", re.I)),
    ("Kotar", re.compile(r"kotar|כותר", re.I)),
]
OPEN_PLATFORMS = {"HebrewBooks.org", "Internet Archive", "NLI free Hebrew serials (SHEF)"}
FREE_RE = re.compile(r"\[?\s*(חינם|free)\s*\]?", re.I)
# "Physical" holdings that are really a pointer to the library's own free scans
# (Florida: location "UF Online / See Link to Connect", the scan in the 856 field)
ONLINE_LOCATION = re.compile(r"see link to connect|\bonline\b", re.I)


def e_platform(collection, note):
    text = f"{collection} {note}"
    for name, pat in E_PLATFORMS:
        if pat.search(text):
            return name
    return ""


SERIAL_MAX = 25          # serial-only title searches: few results, read more of them


def _cql_quote(s):
    return '"' + s.replace("\\", "").replace('"', "") + '"'


class AlmaSRU(Connector):
    kind = "physical"

    def __init__(self, id, name, institution_code, host=None, lat=None, lon=None, max_records=10,
                 kind=None, link_template="", serial_link_template="", archive_link_templates=None):
        if kind:
            self.kind = kind            # "both" for libraries that also link digital copies (NLI)
        self.link_template = link_template   # record page, e.g. "https://.../{mms}"
        self.serial_link_template = serial_link_template   # if serials have their own page (NLI: /journals/)
        # archival items' own pages, by the archive named in 906 ("" = any other); NLI: /archives/
        self.archive_link_templates = archive_link_templates or {}
        self.id = id
        self.name = name
        self.institution_code = institution_code
        self.host = host or "na01.alma.exlibrisgroup.com"
        self.lat, self.lon = lat, lon
        self.max_records = max_records

    @property
    def base_url(self):
        return f"https://{self.host}/view/sru/{self.institution_code}"

    # ------------------------------------------------------------ search

    def search(self, query: Query) -> list[Hit]:
        # Identifier lookups are exact: stop at the first that finds anything.
        ids = []
        if query.mms_id:
            ids.append(f"alma.mms_id={query.mms_id}")
        if query.oclc:
            ids.append(f"alma.other_system_number={_cql_quote('(OCoLC)' + query.oclc)}")
        if query.issn:
            ids.append(f"alma.issn={query.issn}")
        for cql in ids:
            hits = self.search_cql(cql)
            if hits:
                return hits
        # Title lookups: run every variant (both scripts, with/without leading
        # article) and merge -- the first variant's top results are often
        # unrelated books sharing a word, crowding out the serial.
        # The exact catalogued form ('Me-ʻet le-ʻet') comes first: as a phrase
        # it finds the record that its simplified words ('me et le et') bury.
        exact = [f"alma.title={_cql_quote(t)}" for t in dict.fromkeys(
            catalog_title(x) for x in query.all_titles()) if len(t) >= 3]
        title_cql = exact + [f"alma.title all {_cql_quote(v)}"
                             for v in title_variants(*query.all_titles())]
        batches = []
        if query.is_serial:
            # Common periodical titles ("Tsukunft") are buried among books that
            # merely contain the word -- Harvard returns 51 records and the
            # serial comes 31st. Asking for serials (bib level s) first finds
            # it; the unfiltered searches below still catch mis-coded records.
            batches += [self.search_cql(f"{cql} and alma.bib_level=s", SERIAL_MAX) for cql in title_cql]
        batches += [self.search_cql(cql) for cql in title_cql]
        hits = merge_hits(batches)
        if not hits:
            # Every word must match, so one differing word finds nothing ("וספרותי" here,
            # "ספרותי" in the catalog): retry with the first three words.
            short = [f"alma.title all {_cql_quote(' '.join(v.split()[:3]))}"
                     for v in title_variants(*query.all_titles()) if len(v.split()) > 3]
            hits = merge_hits([self.search_cql(cql) for cql in dict.fromkeys(short)])
        if not hits:
            hits = self._wildcard(query)
        return hits

    def _wildcard(self, query):
        """Last resort when nothing at all was found: one word may be spelled differently
        here (Harvard's "Nyu-Yorḳer ṿokhenblaṭ" for "Nyu-yorker vokhnblat"). Keep every
        word but shorten one at a time to its first four letters plus "*"; the other words
        keep the result small. Searches returning nothing or more than WILD_MAX records
        are skipped, so a vague stem can't flood the comparison. Hits are flagged
        "wildcard" so the results can say how they were found."""
        out = []
        for stemmed in wildcard_variants(query.all_titles()):
            cql = f"alma.title all {_cql_quote(stemmed)}"
            body = fetch(self.id, self.base_url, {"version": "1.2", "operation": "searchRetrieve",
                                                  "recordSchema": "marcxml", "maximumRecords": str(WILD_MAX),
                                                  "query": cql}, delay=0.5)
            m = re.search(r"<(?:\w+:)?numberOfRecords>(\d+)<", body)
            total = int(m.group(1)) if m else 0
            if 0 < total <= WILD_MAX:
                for h in self.parse(body):
                    h.flags = list(h.flags or []) + ["wildcard"]
                    h.raw["wildcard_query"] = stemmed
                    out.append(h)
        return merge_hits([out])

    def search_cql(self, cql, max_records=None):
        params = {
            "version": "1.2",
            "operation": "searchRetrieve",
            "recordSchema": "marcxml",
            "maximumRecords": str(max_records or self.max_records),
            "query": cql,
        }
        body = fetch(self.id, self.base_url, params, delay=0.5)
        return self.parse(body)

    # ------------------------------------------------------------ parsing

    def parse(self, xml_text):
        root = ET.fromstring(xml_text)
        diag = root.find(".//{http://www.loc.gov/zing/srw/diagnostic/}message")
        if diag is not None:
            raise RuntimeError(f"{self.id} SRU error: {diag.text}")
        hits = []
        for rec in root.iterfind(".//marc:record", NS):
            hits.extend(self._record_to_hits(rec))
        return hits

    def _record_to_hits(self, rec):
        m = MarcRecord(rec)
        mms = m.control.get("001", "")
        serial = len(m.leader) > 7 and m.leader[7] in "si"
        common = dict(source=self.id, institution=self.name, **m.bib())
        fields = m.fields
        # Archival items (NLI marks them 999 $a ARCHIVE, and names the archive in 906, e.g. CAHJP):
        # letters, clippings and files in personal archives, which have their own kind of page
        sub = lambda tag: [MarcRecord.subdict(f).get("a", "") for f in fields if f.get("tag") == tag]
        archive = ((sub("906") or [""])[0] or "ARCHIVE") if "ARCHIVE" in sub("999") else ""
        page = self.record_url(mms, serial, archive)

        hits = []
        for df in fields:
            tag = df.get("tag")
            sf = MarcRecord.subdict(df)
            if tag == "AVA":
                # AVA: q=library name, c=location name, d=call number,
                # f=item count, t=summary holdings statement
                holdings = sf.get("t", "")
                where = " / ".join(x for x in (sf.get("q") or sf.get("b"), sf.get("c")) if x)
                scan = self._open_scan(fields, sf) if ONLINE_LOCATION.search(where) else None
                if scan:
                    url, platform = scan
                    url = url or page       # the record page leads to the scan
                    hits.append(Hit(**common, physical=False, digital=DigitalStatus.OPEN, location=platform,
                                    holdings=holdings, years=extract_years(holdings), url=url))
                    continue
                hits.append(Hit(**common, physical=True, digital=DigitalStatus.NOT_DIGITAL,
                                location=" / ".join(x for x in (sf.get("q") or sf.get("b"), sf.get("c")) if x),
                                call_number=sf.get("d", ""), holdings=holdings,
                                years=extract_years(holdings),
                                url=page))
            elif tag == "AVE":
                # AVE: m=collection, n=public note, s/t=coverage, u=link.
                # Libraries often attach free scans elsewhere (NLI points to
                # HebrewBooks, the Internet Archive, ...) as portfolios whose
                # collection or note names the platform.
                note = sf.get("n", "")
                platform = e_platform(sf.get("m", ""), note) or next(
                    (n for n in OPEN_SCAN_HOSTS.values() if n in (sf.get("m", ""), sf.get("t", ""))), "")
                free = (bool(FREE_RE.search(note)) or platform in OPEN_PLATFORMS or platform in OPEN_SCAN_HOSTS.values()
                        # open-access collections, e.g. Michigan's "Freely Accessible Arts & Humanities Journals"
                        or bool(re.search(r"\bfreely accessible\b|\bopen access\b", sf.get("m", ""), re.I)))
                hits.append(Hit(**{k: v for k, v in common.items() if k != "raw"}, physical=False,
                                digital=DigitalStatus.OPEN if free else DigitalStatus.RESTRICTED,
                                holdings=sf.get("s", "") or sf.get("t", "") or note,
                                location=platform or sf.get("m", ""),
                                url=sf.get("u", "") or page,
                                raw={**common.get("raw", {}), "collection": sf.get("m", ""), "note": note},
                                flags=[] if free else ["licensed_e_resource"]))
        hits += scan_link_hits(m, common, page,
                               {h.location for h in hits if not h.physical and h.digital == DigitalStatus.OPEN})
        if not hits:
            # Bib record with no inventory attached -- still report it.
            hits.append(Hit(**common, physical=True, url=page, flags=["no_inventory_listed"]))
        return hits

    def record_url(self, mms, serial=False, archive=""):
        arch = archive and (self.archive_link_templates.get(archive) or self.archive_link_templates.get(""))
        template = arch or (serial and self.serial_link_template) or self.link_template
        return template.format(mms=mms) if template and mms else ""

    @staticmethod
    def _open_scan(fields, ava=None):
        """(url or "", platform) of the library's own free scan, or None: from an 856 link,
        or (when the public SRU leaves 856 out, as Florida's does) from the holding's
        location code (UFDC) or a 533 note naming the digital collection."""
        for df in fields:
            if df.get("tag") == "856":
                u = MarcRecord.subdict(df).get("u", "")
                name = next((v for k, v in OPEN_SCAN_HOSTS.items() if k in u), None)
                if name:
                    return u, name
        if (ava or {}).get("j", "").upper() == "UFDC":
            return "", OPEN_SCAN_HOSTS["ufdc.ufl.edu"]
        for df in fields:
            if df.get("tag") == "533":
                note = " ".join(MarcRecord.subdict(df).values())
                if "University of Florida Digital Collections" in note:
                    return "", OPEN_SCAN_HOSTS["ufdc.ufl.edu"]
        return None


class AlmaPrimoSRU(AlmaSRU):
    """Alma SRU library that also has a Primo VE discovery front end, so we
    can link users to a human-readable record page."""

    def __init__(self, *a, primo_base=None, primo_vid=None, **kw):
        super().__init__(*a, **kw)
        self.primo_base, self.primo_vid = primo_base, primo_vid

    def record_url(self, mms, serial=False, archive=""):
        if not (self.primo_base and mms):
            return ""
        return (f"{self.primo_base}/discovery/fulldisplay?docid=alma{mms}"
                f"&vid={self.primo_vid}&context=L")
