import pytest
from pathlib import Path

from holdings_search import DigitalStatus, Hit, Query, get_connector
from holdings_search.matching import ACCEPT, score_hit, verdict
from holdings_search.normalize import extract_years, normalize_title, places_agree, split_title_script

FIXTURES = Path(__file__).parent / "fixtures"


def test_normalize_title_folds_diacritics_and_subtitles():
    assert normalize_title("Yungṿarg / aroysgegeben fun di shuln") == "yungvarg"
    assert normalize_title("ha-Sofer : ḳovets Torani.") == "ha sofer"
    assert normalize_title("יונגווארג /") == "יונגווארג"
    assert normalize_title("Yungṿarg (New York, N.Y.)") == "yungvarg"
    assert normalize_title("ʻAm ha-Torah") == normalize_title("Am ha-Torah")


def test_split_title_script():
    assert split_title_script("Der ortodoks.; דער ארטאדאקס.") == ("Der ortodoks.", "דער ארטאדאקס.")


def test_extract_years():
    assert extract_years("v.1:no.1-12(1937-1938);v.5(1942)") == {1937, 1938, 1942}
    assert extract_years("1895-96") == {1895, 1896}
    assert extract_years("vol. 11, no. 4") == set()


def test_places_agree_across_scripts_and_spellings():
    assert places_agree("New York", "ניו־יורק (ארה״ב)")
    assert places_agree("Nyu-York", "New York, N.Y.")
    assert places_agree("Chicago, Ill.", "שיקאגא")
    assert places_agree("New York", "Ellenville") is False
    assert places_agree("", "New York") is None


def test_alma_sru_parse_gives_bib_and_holdings():
    conn = get_connector("brandeis")
    hits = conn.parse((FIXTURES / "brandeis_sru_yungvarg.xml").read_text("utf-8"))
    assert len(hits) == 1
    h = hits[0]
    assert h.title == "Yungṿarg" and h.title_original == "יונגווארג"
    assert h.place == "New York" and h.oclc == "19068449"
    assert h.record_type == "serial" and h.physical
    assert h.call_number == "PZ90.Y5 Y86"
    assert 1937 in h.years and 1950 in h.years
    assert "docid=alma9911097140101921" in h.url


def test_identifier_match_is_decisive():
    h = score_hit(Query(title="anything", oclc="19068449"), Hit(source="x", title="different", oclc="19068449"))
    assert h.score == 100


def test_non_serial_record_is_penalized():
    q = Query(title_original="יונגווארג", place="New York")
    book = score_hit(q, Hit(source="nli", title="יונגווארג", record_type="book", place="ניו יארק"))
    journal = score_hit(q, Hit(source="nli", title="יונגווארג", record_type="journal", place="ניו יארק"))
    assert verdict(journal.score) == "match"
    assert verdict(book.score) != "match"


def test_weak_title_cannot_reach_match_on_bonuses():
    q = Query(title="Di Tsukunft", place="New York", held_years={1920})
    h = score_hit(q, Hit(source="b", title="Di Yudishe tsuḳunfṭ", record_type="serial",
                         place="New York", years={1920}, digital=DigitalStatus.NOT_DIGITAL))
    assert h.score < ACCEPT


def test_same_title_different_city_is_only_possible():
    q = Query(title_original="די צוקונפט", place="New York")
    h = score_hit(q, Hit(source="nli", title="די צוקונפט", record_type="journal", place="מאסקווע : בונד"))
    assert verdict(h.score) == "possible"


def test_places_across_scripts():
    from holdings_search.normalize import places_agree
    assert places_agree("ירושלים", "Jerusalem") is True
    assert places_agree("ירושלים", "יפו") is False          # same script: compared directly
    assert places_agree("Slutsk", "סלוצק") is None          # cross-script, no alias: no evidence
    assert places_agree("Warsaw", "Vilna") is False


def test_otzar_hebrew_years():
    from holdings_search.connectors.otzar import hebrew_year
    assert hebrew_year('תרס"ט') == 1909
    assert hebrew_year('תשי"ג') == 1953
    assert hebrew_year('ש"ז') == 1547
    assert hebrew_year("") is None


def test_hit_outside_publication_run_capped():
    from holdings_search.matching import ACCEPT, score_hit
    from holdings_search.models import Hit, Query
    q = Query(title="Degel Yisroel", title_original="דגל ישראל", start_year=1927, end_year=1932)
    h = score_hit(q, Hit(source="t", title="דגל ישראל", title_original="דגל ישראל", years={2018}))
    assert h.score < ACCEPT
    held = Query(title="Degel Yisroel", title_original="דגל ישראל", place="New York", held_years=[1930])
    assert score_hit(held, Hit(source="t", title="דגל ישראל", title_original="דגל ישראל", place="ניו יורק",
                               years={1928})).score >= ACCEPT


def test_run_bounds_partial_dates():
    from holdings_search.matching import _run_bounds
    from holdings_search.models import Query
    assert _run_bounds(Query(title="x", start_year=1927, end_year=193)) == (1927, 1939)
    assert _run_bounds(Query(title="x", start_year=19, end_year=19)) == (1900, 1999)
    assert _run_bounds(Query(title="x", start_year=1940, end_year=None)) == (None, None)


def test_otzar_placeholders():
    from holdings_search.connectors.otzar import NO_PLACE, _key, hebrew_year
    assert hebrew_year('חש"ד') is None
    assert _key('חמ"ד') in NO_PLACE


def test_key_from_pasted_json_config():
    from holdings_search.http import _key_from_text
    assert _key_from_text("abc123\n") == "abc123"
    cfg = '{"mcpServers": {"parse": {"url": "u", "headers": {"X-API-Key": "k-1"}}}}'
    assert _key_from_text(cfg) == "k-1"


def test_hebrewbooks_local_search(tmp_path, monkeypatch):
    import json
    from holdings_search.connectors import hebrewbooks_parsebot as hb
    from holdings_search.matching import ACCEPT, score_hit
    from holdings_search.models import Query
    issue = lambda bid, title, place, year: {"book_id": bid, "title": title, "place": place, "year": year,
                                             "url": f"https://hebrewbooks.org/{bid}"}
    store = {"total": 4, "issues": [
        issue("9360", "יגדיל תורה <סלוצק> - שנה ח", "סלוצק", 1909),
        issue("13426", "יגדיל תורה - 1910-1911 תר\"ע-תרע\"א", "סלוצק", 1910),
        issue("13446", "יגדיל תורה - 1986 תשמ\"ו תשרי-כסלו", "ברוקלין", 1986),
        issue("22850", "אגד-המורה", 'חמ"ד', 1931)]}
    f = tmp_path / "hb.json"
    f.write_text(json.dumps(store, ensure_ascii=False), "utf-8")
    monkeypatch.setattr(hb, "CACHE_FILE", f)
    q = Query(title="Yagdil Torah", title_original="יגדיל תורה", place="Slutsk", start_year=1908, end_year=1920)
    hits = [score_hit(q, h) for h in hb.HebrewBooksParseBot().search(q)]
    slutsk = [h for h in hits if h.place == "סלוצק"][0]
    assert slutsk.holdings == "2 issue(s)" and slutsk.score >= ACCEPT
    assert "partial_index" not in slutsk.flags
    brooklyn = [h for h in hits if h.place == "ברוקלין"][0]
    assert brooklyn.score < ACCEPT          # 1986 is outside the 1908-1920 run


def test_hebrewbooks_live_search_only_when_enabled(tmp_path, monkeypatch):
    from holdings_search.connectors import hebrewbooks_parsebot as hb
    from holdings_search.models import Query
    monkeypatch.setattr(hb, "CACHE_FILE", tmp_path / "missing.json")
    calls = []

    def fake_call(self, endpoint, params):
        calls.append((endpoint, params))
        return {"results": [{"book_id": "528", "title": "יגדיל תורה", "place": "ורשה", "year": 1929,
                             "url": "https://hebrewbooks.org/528"}]}
    monkeypatch.setattr(hb.HebrewBooksParseBot, "_call", fake_call)
    q = Query(title="Yagdil Torah", title_original="יגדיל תורה", start_year=1908, end_year=1920)
    assert hb.HebrewBooksParseBot().search(q) == [] and not calls
    hits = hb.HebrewBooksParseBot(live=True).search(q)
    assert calls == [("search_books", {"title": "יגדיל תורה", "year_from": 1906, "year_to": 1922})]
    assert hits and "live_search" in hits[0].flags


def test_hebrewbooks_base_title():
    from holdings_search.connectors.hebrewbooks_parsebot import base_title
    assert base_title("אידישע ליכט Vol. 10 No. 1 Adar 5718") == "אידישע ליכט"
    assert base_title("יגדיל תורה <סלוצק> - שנה ח") == "יגדיל תורה"
    assert base_title("טורי ישורון Teves 5735") == "טורי ישורון"
    assert base_title("בית יעקב No. 168-169 Teves 5734") == "בית יעקב"
    assert base_title("Four epistles to the Jews of England") == "Four epistles to the Jews of England"


def test_alma_ave_platforms():
    from holdings_search.connectors.alma_sru import e_platform
    assert e_platform("", "לחלק ב באתר היברובוקס הקש כאן [חינם]") == "HebrewBooks.org"
    assert e_platform("Otzar HaHochma", "לגרסא האלקטרונית באוסף") == "Otzar HaHochma"
    assert e_platform("", "לחלק ב בארכיון האינטרנט הקש כאן [חינם]") == "Internet Archive"
    assert e_platform("SHEF - Free Hebrew Electronic Serials", "") == "NLI free Hebrew serials (SHEF)"
    assert e_platform("ProQuest", "") == ""


def test_yiddish_ligatures():
    from holdings_search.normalize import normalize_title
    assert normalize_title("דאָס אידישע װאָרט") == normalize_title("דאס אידישע ווארט")
    assert normalize_title("גרינינקע בײמעלעך") == normalize_title("גרינינקע ביימעלעך")


def test_compact_dates():
    from holdings_search.normalize import extract_years
    assert extract_years("19530101") == {1953}
    assert extract_years("1895-96") == {1895, 1896}


def test_short_title_needs_corroboration():
    from holdings_search.matching import ACCEPT, score_hit
    from holdings_search.models import Hit, Query
    q = Query(title="Bet Yaʻakov", title_original="בית יעקב", place="Brooklyn", start_year=1959, end_year=1999)
    bare = score_hit(q, Hit(source="t", title="בית יעקב", title_original="בית יעקב"))
    assert bare.score < ACCEPT
    dated = score_hit(q, Hit(source="t", title="בית יעקב", title_original="בית יעקב", years={1970}))
    assert dated.score >= ACCEPT
    long_q = Query(title="Ha-Mesilah be-Ivrit uve-Idit", title_original="המסלה בעברית ובאידית")
    assert score_hit(long_q, Hit(source="t", title="המסלה בעברית ובאידית",
                                 title_original="המסלה בעברית ובאידית")).score >= ACCEPT


def test_brooklyn_is_new_york():
    from holdings_search.normalize import places_agree
    assert places_agree("Bruḳlin : (Brooklyn, N.Y.", "ניו יורק") is True
    assert places_agree("Brooklyn", "New York, N.Y.") is True


def test_internet_archive_base_title():
    from holdings_search.connectors.internet_archive import _place, base_title
    assert base_title("Nir, 1970") == "Nir"
    assert base_title("Die Zukunft, 18. April, Jahrg. XVI, Bd. 63, Nr 29.") == "Die Zukunft"
    assert base_title("Dos Yidishe folk vol. 3") == "Dos Yidishe folk"
    assert _place("New York : Yeshiva College") == "New York"
    assert _place("Wien Bey A. Edlen v. Schmid") == ""


def test_lccn_identifier_match():
    from holdings_search.matching import score_hit
    from holdings_search.models import Hit, Query
    q = Query(title="Getseltn", lccn="a 50008017 //r84")
    assert score_hit(q, Hit(source="t", title="Other", lccn="a50008017")).score == 100


def test_catalog_title_keeps_romanization():
    from holdings_search.normalize import catalog_title
    assert catalog_title("Me-ʻet le-ʻet") == "Me-ʻet le-ʻet"
    assert catalog_title("Kol Yerushalayim; yarḥon torani le-halakhah") == "Kol Yerushalayim"
    assert catalog_title("Tevunah : ʻAḳlu-fahm.") == "Tevunah"
    assert catalog_title("Shabeś zshurnal [microform].") == "Shabeś zshurnal"


def test_otzar_mixed_group_does_not_corroborate(monkeypatch):
    from holdings_search.connectors.otzar import OtzarHaHochma
    recs = {1: {"places": [{"name": "סוליבה"}], "fromyear": [{"name": 'תרס"ט'}], "authors": []},
            2: {"places": [{"name": "ירושלים"}], "toyear": [{"name": 'תשס"ד'}], "authors": []}}
    monkeypatch.setattr(OtzarHaHochma, "details", lambda self, i: recs[i])
    h = OtzarHaHochma()._title_hit([[1, "בית יעקב", "", ""], [2, "בית יעקב", "", ""]])
    assert "mixed_group" in h.flags and not h.years and not h.place


def test_place_alias_with_qualifier_and_union_list_platform():
    from holdings_search.normalize import places_agree
    from holdings_search.report import platform_of
    assert places_agree("Lyck", "Liḳ [East Prussia") is True
    assert platform_of({"source": "union_list", "location": "", "institution": "חפש – כותר: ״בית יעקב״"}) == "Kotar"


def test_mixed_script_title_split():
    from holdings_search.normalize import split_title_script
    assert split_title_script("Di Tsukunft = צוקונפט : The Future") == ("Di Tsukunft: The Future", "צוקונפט")
    assert split_title_script("צוקונפט = Di Tsukunft") == ("Di Tsukunft", "צוקונפט")
    assert split_title_script("Der ortodoks.; דער ארטאדאקס.") == ("Der ortodoks.", "דער ארטאדאקס.")


def test_upload_swapped_script_columns():
    from holdings_search.web.inputs import query_from_fields
    q = query_from_fields(".בתוכנו", "Be-tokhenu")
    assert q.title == "Be-tokhenu" and q.title_original == ".בתוכנו"


def test_hathifiles_index(tmp_path):
    import gzip
    from holdings_search.hathifiles import FIELDS, Index, build
    def row(htid, access, bib, desc, oclc, title, lang, fmt):
        r = [""] * len(FIELDS)
        vals = dict(htid=htid, access=access, ht_bib_key=bib, description=desc, oclc_num=oclc, title=title,
                    imprint="Farlag, 1945-48.", lang=lang, bib_fmt=fmt, issn="1234-5678" if bib == "1" else "")
        for k, v in vals.items():
            r[FIELDS.index(k)] = v
        return "\t".join(r)
    src = tmp_path / "hf.gz"
    with gzip.open(src, "wt", encoding="utf-8") as f:
        f.write(row("a.1", "allow", "1", "v.1 1945", "10620407", "Getseltn / Eliezer Greenberg.", "yid", "SE") + "\n")
        f.write(row("a.2", "deny", "1", "v.3 1947", "10620407", "Getseltn / Eliezer Greenberg.", "yid", "SE") + "\n")
        f.write(row("b.1", "allow", "2", "", "999", "A cookbook", "eng", "BK") + "\n")     # dropped: English book
        f.write(row("c.1", "deny", "3", "1950", "777", "Di Tsukunft", "yid", "BK") + "\n")  # kept: Yiddish
    out = tmp_path / "hf.sqlite"
    build(src, out)
    idx = Index(out)
    assert idx.by_identifier(oclc="10620407") == ["1"] and idx.by_identifier(issn="12345678") == ["1"]
    assert idx.by_identifier(oclc="999") == []
    assert idx.by_title("getseltn") == ["1"] and idx.by_title("tsukunft") == ["3"]
    rec = idx.record("1")
    assert [v[1] for v in rec["volumes"]] == ["allow", "deny"]


def test_qualifier_with_colon():
    from holdings_search.normalize import normalize_title
    assert normalize_title("Yugnṭ (New York, N.Y. : 1923)") == "yugnt"
    assert normalize_title("Yugnṭ (New York, N.Y. : 1923).") == "yugnt"
    assert normalize_title("Getselṭn : tsṿey monaṭ-shrifṭ") == "getseltn"


def test_different_publication_start_capped():
    from holdings_search.matching import ACCEPT, score_hit
    from holdings_search.models import Hit, Query
    q = Query(title="Yugnt", place="New York", start_year=1923)
    same = Hit(source="cjh", title="Yugnṭ (New York, N.Y. : 1923)", place="Nyu-Yorḳ", raw={"pub_start": "1923"})
    other = Hit(source="cjh", title="Yugnṭ (New York, N.Y. : 1932)", place="Nyu-Yorḳ", raw={"pub_start": "1932"})
    assert score_hit(q, same).score >= ACCEPT
    assert score_hit(q, other).score < ACCEPT


def test_other_title_match_needs_place():
    from holdings_search.matching import ACCEPT, score_hit
    from holdings_search.models import Hit, Query
    q = Query(title="Eynikayt", place="New York", start_year=1940, end_year=1943, other_titles=["Unity"])
    assert score_hit(q, Hit(source="ia", title="Unity", years={1940})).score < ACCEPT
    q2 = Query(title="Yugent zshurnal", place="New York", start_year=1923, other_titles=["Yugnṭ"])
    assert score_hit(q2, Hit(source="cjh", title="Yugnṭ (New York, N.Y. : 1923)", place="Nyu-Yorḳ",
                             raw={"pub_start": "1923"})).score >= ACCEPT


def test_iyp_coverage_and_platforms():
    from holdings_search.connectors.iyp import coverage_en, platform
    assert coverage_en("אַלע נומערן") == "all issues"
    assert coverage_en("כּמעט אַלע נומערן") == "almost all issues"
    assert coverage_en("נומ' 1 ביז 4") == "no. 1 to 4"
    assert platform("babel.hathitrust.org") == "HathiTrust"
    assert platform("www.nli.org.il", "https://www.nli.org.il/he/newspapers/milgroym") == "JPress (NLI Historical Jewish Press)"
    assert platform("epaveldas.lt") == "epaveldas (Lithuania)"


def test_single_form_year_is_a_year_published():
    from holdings_search.web.inputs import query_from_fields
    q = query_from_fields("Tsukunft", dates="1930", single_year_is_held=True)
    assert q.start_year is None and q.held_years == {1930}
    q = query_from_fields("Tsukunft", dates="1892-", single_year_is_held=True)
    assert q.start_year == 1892 and not q.held_years
    assert query_from_fields("Tsukunft", dates="1930").start_year == 1930     # uploads unchanged


def test_iyp_offline_site_is_not_open():
    import json
    from holdings_search.connectors.iyp import IYP, INDEX
    if not INDEX.exists():
        pytest.skip("Index to Yiddish Periodicals list not built (scripts/build_iyp_index.py)")
    from holdings_search.models import DigitalStatus
    rows = [r for r in json.loads(INDEX.read_text("utf-8")) if any("cbj.jhi.pl" in l["host"] for l in r.get("links", []))]
    hits = [h for h in IYP()._hits(rows[0], "") if "cbj.jhi.pl" in h.url]
    assert hits and all(h.digital == DigitalStatus.ONSITE_ONLY and "temporarily offline" in h.location for h in hits)


def test_europeana_title_and_years():
    from holdings_search.connectors.europeana import _main_title, _years
    assert _main_title("אונזער וועג : ארטאדאקסיש וואכענבלאט") == "אונזער וועג"
    assert _main_title("ביבליאטעק גרינינקע ביימעלעך. ראטשילד : א מעשהלע") == "ביבליאטעק גרינינקע ביימעלעך"
    assert _years({"1924-1931"}) == set(range(1924, 1932))
    assert _years({"1929", "1927"}) == {1927, 1928, 1929}
    assert _years(set()) == set()


def test_offline_sites():
    from holdings_search.offline import offline
    assert offline("http://cbj.jhi.pl/documents/543465/0/")[0].startswith("Central Jewish Library")
    assert offline("https://www.epaveldas.lt/preview?id=1") is None


def test_suggest_fixes_typos():
    from holdings_search.suggest import suggest
    if not suggest("Getsletn"):
        pytest.skip("no local title lists to suggest from (build them with scripts/build_*.py)")
    assert suggest("Getsletn")[0]["title"] == "Getseltn"
    assert suggest("", "געצעטלן")[0]["title"] == "געצעלטן"
    assert suggest("Getseltn") == []


def test_templates_compile():
    from pathlib import Path
    from jinja2 import Environment, FileSystemLoader
    d = Path(__file__).resolve().parent.parent / "holdings_search" / "web" / "templates"
    env = Environment(loader=FileSystemLoader(str(d)))
    for f in d.glob("*.html"):
        env.get_template(f.name)


def test_cjh_permalinks():
    from holdings_search.connectors.primo_classic import PrimoClassic
    c = PrimoClassic("cjh", "CJH", "https://search.cjh.org", inst="CJH", vid="beta", scope="CJH_SCOPE",
                     permalink="https://links.cjh.org/primo/{id}")
    assert c._link("CJH_ALEPH000306471", {}) == "https://links.cjh.org/primo/CJH_ALEPH000306471"
    assert c._link("dedupmrg267934492", {"lds29": ["CJH_ALEPH000042705", "CJH_ALEPH000382013"]}) \
        == "https://links.cjh.org/primo/CJH_ALEPH000042705"
    assert "fulldisplay?docid=dedupmrg1" in c._link("dedupmrg1", {})


def test_data_notes_and_snapshots():
    from holdings_search.report import data_note, fmt_date
    assert fmt_date("2026-11-20") == "20 Nov 2026"
    assert data_note({"data": "CJH catalog export", "as_of": "2026-11-20"}) == "CJH catalog export, 20 Nov 2026"
    assert data_note({"data": "", "as_of": ""}) == ""
    from holdings_search.connectors.cjh import _forms
    assert "tsukunft" in _forms("Di Tsukunft (New York, NY) : The Zukunft")


def test_coverage_reader():
    from holdings_search.coverage import covers
    assert covers("v.23:no.10(1918)-v.23:no.11(1918); v.36:no.11(1931)", year=1918) is True
    assert covers("v.23:no.10(1918)-v.23:no.11(1918); v.36:no.11(1931)", year=1920) is False
    assert covers("Partial holdings: 1892-1897; 1902-1963; Jan. 1964", year=1899) is False
    assert covers("Partial holdings: 1892-1897; 1902-1963; Jan. 1964", year=1930) is True
    assert covers("v. 1-2 (1910-1911); v. 3-4 (1912-1913)", volume=3) is True
    assert covers("v. 1-2 (1910-1911); v. 3-4 (1912-1913)", volume=7) is False
    assert covers("Available from 01/01/2003 until 12/31/2015.", year=2018) is False
    assert covers("Available from 2000.", year=2020) is True
    assert covers("1902-12-01 – 1908-10-30", year=1905) is True
    assert covers("1998-", year=2005) is True
    assert covers("v.48(1944:Dec.)-v.49(1946:May)", volume=48) is True
    assert covers("YIVO library has on Microfilm: 1892-1962, v. 1-67", volume=30) is True
    assert covers("Vol. 2/1; Vol. 2/2; Vol. 4-5", volume=3) is False
    assert covers("4 item(s) in 'americana'", year=1920) is None          # says nothing: never "doesn't have"
    assert covers('דפי זיעור תרצ"ג, א-ג', year=1933) is True             # תרצ"ג = 5693 = 1932/33


def test_coverage_ignores_date_note():
    from holdings_search.coverage import covers
    assert covers("1893 (no. [4] – July) · Index to Yiddish Periodicals list, 16 Nov 2026", year=1918) is False
    assert covers("1902-1963 · CJH catalog export, 20 Nov 2026", year=1930) is True


def test_wildcard_variants():
    from holdings_search.connectors.base import wildcard_variants
    assert wildcard_variants(["Nyu-yorker vokhnblat"]) == ["nyu yorker vokh*", "nyu york* vokhnblat"]
    assert wildcard_variants(["Der vweker"]) == []          # one word plus an article: too broad
    assert wildcard_variants(["Di Tsukunft"]) == []


def test_niborski_list_parsing():
    import sys
    sys.path.insert(0, "scripts")
    from build_niborski_list import parse
    keep, dropped = parse("""דאָס וואָכענבלאַט (קאָפּנהאַגן, 1911–1921)
(עטלעכע נומערן האָבן אַ טייל אויף דעניש אונטערן טיטל: Mosaisk Ugeblad)
https://example.org/a

נײַע פּרעסע [יוביליי נומערן] (פּאַריז, 1949–1974)
https://example.org/b

מסורה בלעטער (לאָדזש, 1926)
https://www.hebrewbooks.org/home.aspx
""")
    assert [e["title"] for e in keep] == ["דאָס וואָכענבלאַט", "נײַע פּרעסע"]
    assert keep[0]["other_titles"] == ["Mosaisk Ugeblad"] and keep[1]["coverage"] == "יוביליי נומערן"
    assert [e["title"] for e in dropped] == ["מסורה בלעטער"]      # a collection's home page, not the periodical


def test_scan_links_from_856():
    import xml.etree.ElementTree as ET
    from holdings_search.connectors.base import scan_link_hits
    from holdings_search.marc import MarcRecord
    xml = """<record xmlns="http://www.loc.gov/MARC21/slim"><leader>00000nas a2200000 a 4500</leader>
      <controlfield tag="001">1</controlfield>
      <datafield tag="245" ind1="0" ind2="0"><subfield code="a">Di Tsukunft</subfield></datafield>
      <datafield tag="856" ind1="4" ind2="1"><subfield code="3">v.2</subfield><subfield code="u">http://www.archive.org/details/a</subfield></datafield>
      <datafield tag="856" ind1="4" ind2="1"><subfield code="3">v.5 (1896)</subfield><subfield code="u">http://www.archive.org/details/b</subfield></datafield>
      <datafield tag="856" ind1="4" ind2="2"><subfield code="u">http://example.com/toc</subfield></datafield>
    </record>"""
    m = MarcRecord(ET.fromstring(xml))
    hits = scan_link_hits(m, dict(source="x", institution="X", **m.bib()), "https://record/1")
    assert len(hits) == 1 and hits[0].location == "Internet Archive"
    assert hits[0].holdings == "v.2; v.5 (1896)" and hits[0].url == "https://record/1" and 1896 in hits[0].years


def test_catalog_identifiers_only_from_good_library_matches():
    from holdings_search.engine import SourceResult, catalog_identifiers
    from holdings_search.models import Hit
    good = Hit(source="harvard", institution="H", title="Di tsukunft", issn="0044-5460", physical=True)
    good.score = 95
    weak = Hit(source="mit", institution="M", title="Tsukunft", oclc="123", physical=True)
    weak.score = 70
    wild = Hit(source="bc", institution="B", title="Tsukunft", oclc="456", physical=True, flags=["wildcard"])
    wild.score = 90
    res = {"harvard": SourceResult("harvard", hits=[good]), "mit": SourceResult("mit", hits=[weak]),
           "bc": SourceResult("bc", hits=[wild])}
    assert catalog_identifiers(res, Query(title="Di tsukunft")) == [("", "0044-5460", "")]


def test_hebrew_years():
    from holdings_search.coverage import covers
    from holdings_search.hebdate import gregorianize, parse_user_year
    from holdings_search.normalize import extract_years
    assert gregorianize('[תשל"ז]') == "[1976/1977]"
    assert gregorianize('תרפ"ד/ה') == "1923-1925"
    assert gregorianize("v. 10 (729); v. 9 (729)") == "v. 10 (1968/1969); v. 9 (1968/1969)"
    assert gregorianize("706: num. 22, 25") == "1945/1946: num. 22, 25"
    assert gregorianize("gilayon 6 (Nisan 701)") == "gilayon 6 (Nisan 1941)"      # a month picks one year
    assert gregorianize("v.1 (Siṿan [5]707)") == "v.1 (Siṿan 1947)"
    assert gregorianize("1992/3") == "1992/1993"
    assert gregorianize("v.1-3 1972/73-75/76") == "v.1-3 1972/1973-1975/1976"
    # not years: issue numbers, acronyms, page and issue numbers, short forms beside Gregorian years
    for t in ["מס' קכ\"ג", '<על התנ"ך>', "p. 729", "kerekh 1-46 (1-273/276)", "חוב' י\"ב",
              "1 (721 [1960 or 1961])-", "no.637/638 (Mar./Apr. 1967)"]:
        assert gregorianize(t) == t, t
    assert covers('תש"ל-', year=2000) is True
    assert covers("706: num. 22, 25 ; 707: num. 28/29", year=1950) is False
    assert extract_years("1997/98-2001/02") == {1997, 1998, 1999, 2000, 2001, 2002}
    for typed in ['תשנ"ג', "ה'תשנ\"ג", 'שנ"ג', "5753", "753"]:
        assert parse_user_year(typed) == {1992, 1993}, typed
    assert parse_user_year("1992") == {1992}


def test_holdings_comparison():
    from holdings_search.compare import adds, run_years
    a = adds("v.25-40; 1920-1935", "1892-1962, v. 1-67")
    assert a["text"] == "+ 1892–1919, 1936–1962; v.1–24, 41–67"
    assert adds("1920-1935", "1925-1930")["text"] == ""                       # nothing you lack
    assert adds("1920-1935", "4 item(s)") is None                             # can't compare: never "nothing"
    assert adds('תר"פ-תרצ"ה', "1918-1922")["text"] == "+ 1918"                # Hebrew years on your side
    assert adds("1920-1935", "1900-1950", run_years(1915, 1940))["text"] == "+ 1915–1919, 1936–1940"


def test_upload_holdings_column():
    from holdings_search.web.inputs import parse_upload
    qs, _ = parse_upload("t.csv", b"Title,Dates,Our holdings\nDi tsukunft,1892-1990,v.25-40\n")
    assert qs[0].holdings == "v.25-40" and qs[0].start_year == 1892


def test_uli_holders():
    import xml.etree.ElementTree as ET
    from holdings_search.connectors.uli import ULI
    xml = """<record xmlns="http://www.loc.gov/MARC21/slim"><leader>00000nas a2200000 a 4500</leader>
      <controlfield tag="001">99863587808422</controlfield>
      <datafield tag="245" ind1="0" ind2="0"><subfield code="a">די צוקונפט</subfield></datafield>
      <datafield tag="991" ind1=" " ind2=" "><subfield code="a">HUJ</subfield><subfield code="h">1902-1987;1991-1996</subfield></datafield>
      <datafield tag="991" ind1=" " ind2=" "><subfield code="a">HAI</subfield><subfield code="h">מצאי: ג'-פ"ג, תרפ"ד-תשס"ד</subfield></datafield>
      <datafield tag="991" ind1=" " ind2=" "><subfield code="a">TAU</subfield></datafield>
      <datafield tag="991" ind1=" " ind2=" "><subfield code="a">ACH</subfield><subfield code="h">Online access (restricted)</subfield></datafield>
      <datafield tag="991" ind1=" " ind2=" "><subfield code="a">OPEN_ACCESS</subfield><subfield code="h">באתר הספרייה הלאומית [חינם]</subfield><subfield code="u">https://www.nli.org.il/x</subfield></datafield>
    </record>"""
    hits = ULI()._record_to_hits(ET.fromstring(xml))
    by = {h.location: h for h in hits}
    assert "Tel Aviv University" not in by                                     # searched directly
    assert by["Hebrew University"].holdings == "Hebrew University: 1902-1987;1991-1996"
    assert 1950 in by["Haifa University"].years                               # Hebrew years read
    assert by["Israeli academic libraries (licensed)"].digital.name == "RESTRICTED"
    assert any(h.digital.name == "OPEN" and h.url == "https://www.nli.org.il/x" for h in hits)
    assert by["Hebrew University"].url.endswith("docid=alma99863587808422&vid=972NNL_ULI_C:MAIN")


def test_missing_lists_are_not_holdings():
    from holdings_search.coverage import covers
    t = "1902-1987;1991-1996 [Missing Volumes:1892-1897,1905, 1914] ;[Incomplete Volumes: 1916]"
    assert covers(t, 1895) is False and covers(t, 1906) is True and covers(t, 1916) is True
    assert covers(t, 1905) is False and covers(t, 1914) is False             # inside the range, but missing
    assert covers("1920-1930 (lacking 1925)", 1931) is False


def test_hebrew_full_and_defective_spelling():
    from holdings_search.matching import score_hit
    from holdings_search.models import Hit
    from holdings_search.normalize import hebrew_defective, looks_yiddish, title_variants
    assert hebrew_defective("הדואר") == hebrew_defective("הדאר")
    assert hebrew_defective("תקווה") == hebrew_defective("תקוה")
    assert "הדאר" in title_variants("הדואר") and "עתון" in title_variants("עיתון")
    # Yiddish spells vowels with vav/yod: no defective search forms
    assert looks_yiddish("די צוקונפט") and title_variants("די צוקונפט") == ["די צוקונפט", "צוקונפט"]
    assert not looks_yiddish("תקווה") and not looks_yiddish("ידיעות אחרונות")
    h = score_hit(Query(title_original="הדואר", place="New York"),
                  Hit(source="x", institution="X", title="", title_original="הדאר", place="ניו-יורק", record_type="serial"))
    assert h.score >= 80, h.score_notes


def test_nli_archive_record_links():
    # NLI archive items (999 $a ARCHIVE) have /archives/ pages, CAHJP's under its own prefix
    conn = get_connector("nli_catalog")
    mms = "990035947140205171"
    assert conn.record_url(mms, archive="ARCHIVE") == f"https://www.nli.org.il/en/archives/NNL_ARCHIVE_AL{mms}"
    assert conn.record_url(mms, archive="CAHJP") == f"https://www.nli.org.il/en/archives/NNL_CAHJP{mms}"
    assert conn.record_url(mms, serial=True).startswith("https://www.nli.org.il/he/journals/")
    assert "/books/" in conn.record_url(mms)
