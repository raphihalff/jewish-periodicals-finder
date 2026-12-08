"""Israel Union List (ULI): the union catalog of Israel's academic and research
libraries, kept by the National Library of Israel -- one search covers the Hebrew
University, Bar-Ilan, Haifa, the Technion, Ariel, Hebrew Union College (Jerusalem),
Yad Vashem, Yad Ben-Zvi and some fifty colleges.

Public Alma SRU on the network (eu01 / 972NNL_ULI_C). Each union record lists its
holders in field 991: $a institution code, $k that library's record number, $h a
holdings statement where the library gives one ("Nos.1-32,1979-1987", "מצאי: 33;
תשמ"ח - 76"), or "Online access (restricted)" for licensed e-copies. $a OPEN_ACCESS
with $u is a free scan. Links go to the union record in ULI's catalog
(uli.nli.org.il), which shows every holder.

Tel Aviv University, Ben-Gurion and the National Library are searched directly (with
fuller holdings), so their ULI entries are left out.
"""

import re

from ..marc import MarcRecord
from ..models import DigitalStatus, Hit
from ..normalize import clean, extract_years
from .alma_sru import AlmaSRU, e_platform

RECORD = "https://uli.nli.org.il/discovery/fulldisplay?docid=alma{mms}&vid=972NNL_ULI_C:MAIN"
SEARCHED_DIRECTLY = {"TAU", "BGU", "NNL"}
# Institution codes -> names, from ULI's own catalog labels (fulldisplay.mayAlsoBeHeldBy.*)
NAMES = {
    "AAC": "Academic Arab College for Education in Israel, Haifa",
    "AFK": "Afeka Tel-Aviv Academic College of Engineering",
    "AHV": "Achva College",
    "BAR": "Bar-Ilan University",
    "BBR": "Beit Berl College",
    "BGU": "Ben-Gurion University",
    "BIC": "Alqasemi College",
    "BRO": "Brookdale Institute",
    "BZL": "Bezalel Academy of Arts and Design",
    "CMA": "College of Management Academic Studies (COLMAN)",
    "DYL": "David Yellin College",
    "EFR": "Efrata-Emuna College",
    "EMY": "Emek Yezreel College",
    "GCL": "Gordon College",
    "HAD": "Jerusalem Multidisciplinary College",
    "HAI": "Haifa University",
    "HIT": "Holon Institute of Technology",
    "HMD": "Hemdat Academic College",
    "HRZ": "Herzog College . Har Etzion - Lifshitz",
    "HUC": "Hebrew Union College",
    "HUJ": "Hebrew University",
    "IAA": "Israel Antiquities Authority",
    "IDC": "Interdisciplinary Center",
    "IML": "The Israel Museum Jerusalem",
    "JCT": "Lev Academic Center",
    "JVC": "Kinneret College",
    "KCL": "Kaye College",
    "LEV": "Levinsky-Wingate Academic College",
    "MNG": "Sapir College",
    "MTA": "The Academic College of Tel Aviv-Yaffo",
    "MTL": "The Tel Aviv Art Museum",
    "NAC": "Netanya Academic College",
    "NNL": "National Library",
    "NYP": "New York Public Library",
    "OBC": "Ort Braude College",
    "ONO": "Ono Academic College",
    "OPEN_ACCESS": "*** Online access (free) ***",
    "ORA": "Oranim College",
    "OTC": "Orot Israel College",
    "OTHER": "܀܀܀ Other Libraries ܀܀܀",
    "OUI": "Open University",
    "PAC": "Peres Academic Center",
    "RUB": "Jerusalem Academy of Music and Dance",
    "RUP": "Ruppin Academic Center",
    "SCE": "Sami Shamoon College",
    "SHK": "Shenkar College of Engineering and Design",
    "SHN": "Shaanan College",
    "SKL": "Seminar Ha-Kibbutzim College",
    "SLM": "Shalem College",
    "SZB": "Tel-Aviv Public Libraries",
    "TAU": "Tel Aviv University",
    "TCL": "Talpiot College",
    "TEC": "Technion",
    "THI": "Tel-Hai College",
    "TZF": "Zefat Academic College",
    "ULS": "Another Israeli library (ULS)",
    "WGC": "Western Galilee College",
    "WIS": "Weizmann Institute",
    "WZO": "Wizo School of Design & Education",
    "YBC": "Yiddish Book Center",
    "YBZ": "Yad Ben Zvi Library",
    "YDL": "Yad Vashem",
    "YIV": "Yivo Library",
    "YSH": "Ariel University"
}


def holder_name(code, note=""):
    if code == "OTHER" and note:
        return clean(note.split(":")[0])          # "Habermann Institute: מצאי: ..."
    return NAMES.get(code, code)


def statement(note):
    """'מצאי: 33; תשמ"ח - 76' / 'Holdings: 2-92 1979-2003' -> the statement alone."""
    note = re.sub(r"^\s*[^:]{0,40}:\s*(?=מצאי|Holdings)", "", note or "")
    return clean(re.sub(r"^\s*(?:מצאי|Holdings)\s*:\s*", "", note, flags=re.I))


class ULI(AlmaSRU):
    def __init__(self):
        super().__init__("uli", "Israel Union List (ULI)", "972NNL_ULI_C",
                         host="eu01.alma.exlibrisgroup.com", lat=31.7683, lon=35.2137, max_records=20,
                         link_template=RECORD)

    def _record_to_hits(self, rec):
        m = MarcRecord(rec)
        mms = m.control.get("001", "")
        common = dict(source=self.id, institution=self.name, **m.bib())
        url = self.record_url(mms)
        hits, licensed = [], []
        for df in m.tagged("991"):
            sd = MarcRecord.subdict(df)
            code, note = sd.get("a", ""), sd.get("h", "")
            if code in SEARCHED_DIRECTLY or not code:
                continue
            if code == "OPEN_ACCESS":
                hits.append(Hit(**common, physical=False, digital=DigitalStatus.OPEN,
                                location=e_platform("", note) or "National Library of Israel",
                                holdings="", url=sd.get("u", "") or url))
                continue
            name = holder_name(code, note)
            if re.search(r"open access", note, re.I) and re.search(r"online", note, re.I):
                continue                        # a vendor's open-access e-journal listing, not this library's copy
            if re.match(r"\s*online access", note, re.I):
                licensed.append(name)           # often a dozen colleges with the same vendor package
                continue
            held = statement(note) if code != "OTHER" else statement(note.split(":", 1)[1] if ":" in note else "")
            hits.append(Hit(**common, physical=True, digital=DigitalStatus.NOT_DIGITAL, location=name,
                            holdings=f"{name}: {held}" if held else name, years=extract_years(held),
                            url=url))
        if licensed:
            hits.append(Hit(**common, physical=False, digital=DigitalStatus.RESTRICTED,
                            location="Israeli academic libraries (licensed)",
                            holdings="Online with a login at: " + ", ".join(sorted(set(licensed))), url=url,
                            flags=["licensed_e_resource"]))
        return hits
