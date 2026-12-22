"""Connector registry. Add a source by instantiating it in `_build()`.

Physical-holdings libraries carry lat/lon so callers can pick "libraries
within N miles"; connection details were verified 2026-10-18 (see
data/registry/ for how they were found).
"""

import math

from .alma_sru import AlmaPrimoSRU, AlmaSRU
from .cjh import CJH
from .base import Connector
from .hathitrust import HathiTrust
from .hebrewbooks_parsebot import HebrewBooksParseBot
from .internet_archive import InternetArchive
from .europeana import Europeana
from .iyp import IYP
from .niborski import Niborski
from .uli import ULI
from .archive_yiddish import ArchiveYiddish
from .loc_newspapers import LOCNewspapers
from .jpress import JPress
from .nli import NLI
from .nypl import NYPL
from .otzar import OtzarHaHochma
from .primo_classic import PrimoClassic
from .union_list import UnionList
from .worldcat_parsebot import WorldCatParseBot
from .z3950 import Z3950

_registry: dict[str, Connector] | None = None

ALMA = "{pod}.alma.exlibrisgroup.com"


def alma(id, name, inst, pod, lat, lon, **kw):
    cls = AlmaPrimoSRU if "primo_base" in kw else AlmaSRU
    return cls(id, name, inst, host=ALMA.format(pod=pod), lat=lat, lon=lon, **kw)


CJH_PARTNERS = {
    "YIVO": "YIVO Institute for Jewish Research", "YIVOL": "YIVO Institute for Jewish Research",
    "LBI": "Leo Baeck Institute", "AJHS": "American Jewish Historical Society",
    "ASF": "American Sephardi Federation", "YUM": "Yeshiva University Museum",
    "CJH": "Center for Jewish History",
}


def _build():
    return [
        # --- Boston area
        alma("brandeis", "Brandeis University Library", "01BRAND_INST", "na01", 42.3660, -71.2595,
             primo_base="https://search.library.brandeis.edu", primo_vid="01BRAND_INST:BRAND"),
        alma("harvard", "Harvard Library", "01HVD_INST", "na03", 42.3744, -71.1169,
             primo_base="https://hollis.harvard.edu", primo_vid="01HVD_INST:HVD2"),
        alma("mit", "MIT Libraries", "01MIT_INST", "na06", 42.3601, -71.0942,
             primo_base="https://mit.primo.exlibrisgroup.com", primo_vid="01MIT_INST:MIT"),
        alma("bc", "Boston College Libraries", "01BC_INST", "na03", 42.3355, -71.1685,
             primo_base="https://bc.primo.exlibrisgroup.com", primo_vid="01BC_INST:bclib"),
        alma("bu", "Boston University Libraries", "01BOSU_INST", "na03", 42.3505, -71.1054,
             primo_base="https://bu.primo.exlibrisgroup.com", primo_vid="01BOSU_INST:BU"),
        alma("tufts", "Tufts University Libraries", "01TUN_INST", "na01", 42.4075, -71.1190,
             primo_base="https://tufts.primo.exlibrisgroup.com", primo_vid="01TUN_INST:01TUN"),
        # --- Providence / New Haven / New Jersey / Philadelphia
        alma("brown", "Brown University Library", "01BU_INST", "na07", 41.8268, -71.4025,
             primo_base="https://bruknow.library.brown.edu", primo_vid="01BU_INST:BROWN"),
        alma("yale", "Yale University Library", "01YALE_INST", "na05", 41.3163, -72.9223,
             link_template="https://search.library.yale.edu/catalog/{mms}"),
        alma("princeton", "Princeton University Library", "01PRI_INST", "na05", 40.3431, -74.6551,
             link_template="https://catalog.princeton.edu/catalog/{mms}"),
        alma("rutgers", "Rutgers University Libraries", "01RUT_INST", "na04", 40.5008, -74.4474,
             primo_base="https://rutgers.primo.exlibrisgroup.com", primo_vid="01RUT_INST:01RUT"),
        alma("jhu", "Johns Hopkins University Libraries", "01JHU_INST", "na07", 39.3299, -76.6205,
             primo_base="https://catalyst.library.jhu.edu", primo_vid="01JHU_INST:JHU"),
        # Ann Arbor, like Gainesville, is outside the usual radius: searched when picked
        alma("umich", "University of Michigan Library", "01UMICH_INST", "na04", 42.2780, -83.7382,
             link_template="https://search.lib.umich.edu/catalog/record/{mms}"),
        # Gainesville is outside the usual radius: searched when picked, or with a very large radius
        alma("ufl", "University of Florida George A. Smathers Libraries", "01FALSC_UFL", "na07", 29.6481, -82.3437,
             primo_base="https://ufl-flvc.primo.exlibrisgroup.com", primo_vid="01FALSC_UFL:UFL"),
        alma("penn", "University of Pennsylvania Libraries", "01UPENN_INST", "na03", 39.9522, -75.1932,
             link_template="https://find.library.upenn.edu/catalog/{mms}"),
        # --- New York
        alma("nyu", "NYU Libraries", "01NYU_INST", "na07", 40.7295, -73.9965,
             primo_base="https://search.library.nyu.edu", primo_vid="01NYU_INST:NYU"),
        alma("jts", "Jewish Theological Seminary Library", "01JTS_INST", "na07", 40.8115, -73.9600,
             primo_base="https://makor.primo.exlibrisgroup.com", primo_vid="01JTS_INST:01JTS"),
        Z3950("columbia", "Columbia University Libraries", "z3950.folio.ebsco.com:2100/columbia",
              40.8075, -73.9626, hebrew_index=False, link_template="https://clio.columbia.edu/catalog/{id}"),
        CJH("cjh", "Center for Jewish History", "https://search.cjh.org", inst="CJH", vid="beta",
                     scope="CJH_SCOPE", lat=40.7383, lon=-73.9929, partners=CJH_PARTNERS,
                     permalink="https://links.cjh.org/primo/{id}"),
        NYPL(),
        Z3950("cornell", "Cornell University Library", "z3950.folio.ebsco.com:2100/cornell", 42.4534, -76.4735,
              hebrew_index=False, link_template="https://catalog.library.cornell.edu/catalog/{id}"),
        # --- National / international catalogs (no radius filter applies)
        Z3950("loc", "Library of Congress", "lx2.loc.gov:210/LCDB", 38.8887, -77.0047, opac=False,
              link_template="https://lccn.loc.gov/{lccn}"),
        alma("nli_catalog", "National Library of Israel (catalog)", "972NNL_INST", "eu01", 31.7767, 35.1972,
             max_records=25, kind="both", link_template="https://www.nli.org.il/en/books/NNL_ALEPH{mms}/NLI",
             serial_link_template="https://www.nli.org.il/he/journals/NNL-Journals{mms}/NLI",
             archive_link_templates={"CAHJP": "https://www.nli.org.il/en/archives/NNL_CAHJP{mms}",
                                     "": "https://www.nli.org.il/en/archives/NNL_ARCHIVE_AL{mms}"}),
        alma("tau", "Tel Aviv University Libraries", "972TAU_INST", "eu02", 32.1133, 34.8044,
             primo_base="https://tau.primo.exlibrisgroup.com", primo_vid="972TAU_INST:TAU"),
        alma("bgu", "Ben-Gurion University Library", "972BGU_INST", "eu02", 31.2622, 34.8013,
             primo_base="https://bgu.primo.exlibrisgroup.com", primo_vid="972BGU_INST:972BGU"),
        ULI(),
        # --- Digital sources
        NLI(),
        JPress(),
        IYP(),
        Niborski(),
        ArchiveYiddish(),
        LOCNewspapers(),
        Europeana(),
        OtzarHaHochma(),
        HathiTrust(),
        InternetArchive(),
        UnionList(),
        WorldCatParseBot(),
        HebrewBooksParseBot(),
    ]


def _reg():
    global _registry
    if _registry is None:
        _registry = {c.id: c for c in _build()}
    return _registry


def get_connector(id) -> Connector:
    return _reg()[id]


def list_connectors(available_only=False) -> list[Connector]:
    return [c for c in _reg().values() if c.available() or not available_only]


def miles_between(lat1, lon1, lat2, lon2):
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * r * math.asin(math.sqrt(a))


def connectors_near(lat, lon, miles, kind="physical"):
    """Physical-holdings connectors within `miles` of a point, nearest first."""
    out = []
    for c in list_connectors(available_only=True):
        if c.kind != kind or getattr(c, "lat", None) is None:
            continue
        d = miles_between(lat, lon, c.lat, c.lon)
        if d <= miles:
            out.append((d, c))
    return [c for _, c in sorted(out, key=lambda x: x[0])]
