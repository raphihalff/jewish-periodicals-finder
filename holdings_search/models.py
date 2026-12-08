"""Shared data model: what goes into a search (Query) and what comes back
from every connector (Hit), so sources can be compared and merged."""

from dataclasses import dataclass, field
from enum import Enum


class DigitalStatus(str, Enum):
    """How (and whether) a digital copy can be read."""
    OPEN = "open"                  # freely viewable online
    RESTRICTED = "restricted"      # digitized, but subscription/login/copyright-limited
    ONSITE_ONLY = "onsite_only"    # digitized, viewable only at the holding library
    NOT_DIGITAL = "not_digital"    # record is for a physical copy only
    UNKNOWN = "unknown"


@dataclass
class Query:
    """One title to look for. Only `title` or `title_original` is required;
    every other field improves matching accuracy."""
    title: str = ""                 # transliterated / Latin-script title
    title_original: str = ""        # original-script title (Hebrew, Yiddish, ...)
    place: str = ""                 # place of publication
    start_year: int | None = None
    end_year: int | None = None
    held_years: set[int] = field(default_factory=set)   # years actually held, for coverage comparison
    oclc: str = ""
    issn: str = ""
    lccn: str = ""
    mms_id: str = ""                # Alma record id at the querying library
    is_serial: bool = True
    ref: str = ""                   # caller's row id, passed through untouched
    # Other titles the publication is known by (MARC 246, former/later titles):
    # catalogs disagree on which is the main title ("Yugenṭ zshurnal" vs "Yugnṭ").
    other_titles: list[str] = field(default_factory=list)
    # What the searcher's own library holds ("v.1-10; 1920-1935"), to show what others add
    holdings: str = ""

    MAX_OTHER_TITLES = 2

    def all_titles(self):
        """Main title, original-script title, then up to two other titles -- unique, non-empty."""
        out = [self.title, self.title_original] + list(self.other_titles or [])[: self.MAX_OTHER_TITLES]
        return [t for t in dict.fromkeys(t.strip() for t in out if t and t.strip())]


@dataclass
class Hit:
    """One record returned by a connector, normalized across sources."""
    source: str                     # connector id, e.g. "brandeis", "nli", "worldcat_parsebot"
    title: str
    title_original: str = ""
    place: str = ""
    dates: str = ""                 # publication dates as the source gives them
    years: set[int] = field(default_factory=set)   # years the source holds/digitized, when known
    institution: str = ""           # holding library or digital repository
    location: str = ""              # branch / shelving location
    call_number: str = ""
    holdings: str = ""              # holdings statement (volumes/years held)
    physical: bool = False
    digital: DigitalStatus = DigitalStatus.NOT_DIGITAL
    url: str = ""
    oclc: str = ""
    issn: str = ""
    lccn: str = ""
    record_id: str = ""             # source's own id (MMS id, NLI id, ...)
    record_type: str = ""           # source's type label (journal, book, serial, ...)
    distance_miles: float | None = None
    flags: list[str] = field(default_factory=list)  # e.g. "third_party_scrape"
    score: float | None = None      # filled in by matching.score_hit
    score_notes: str = ""
    raw: dict = field(default_factory=dict, repr=False)
