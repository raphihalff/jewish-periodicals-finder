"""Europeana (europeana.eu): the EU aggregator of digitized library and archive
collections. Reaches scans held by the Lithuanian National Library (epaveldas),
the Jewish Historical Institute (Warsaw), the Jagiellonian Library, the BnF,
YIVO, NLI and others, none of which has a public search API of its own.

Searched through Europeana's public SPARQL endpoint (no key needed), with
Virtuoso's full-text index on titles. The endpoint sits behind Cloudflare,
which challenges long or complex queries, so each search is three short ones:
  1. titles containing the query's words -> proxy records, dates, types
  2. those records' aggregations -> holding library, link, rights
  3. the libraries' English names
Europeana describes items (issues, booklets), not titles: records are grouped
by main title and holding library, and each group becomes one hit. Titles are
searched in Hebrew script only -- European catalogs romanize Yiddish their own
way (Polish, Lithuanian, German spellings), so a romanized query rarely agrees.
"""

import json
import re
from urllib.parse import quote

from ..http import FetchError, fetch, get_api_key
from ..models import DigitalStatus, Hit, Query
from ..normalize import is_hebrew_script, normalize_title, similarity, strip_article
from ..offline import offline
from .base import Connector

ENDPOINT = "https://api.europeana.eu/sparql/"
SEARCH_API = "https://api.europeana.eu/record/v2/search.json"     # fallback; needs a free personal key
HEADERS = {"Accept": "application/sparql-results+json", "User-Agent": "JewishPeriodicalsFinder/0.1"}
MAX_WORDS = 4
MAX_ITEMS = 300
MAX_GROUPS = 6
MIN_GROUP_SIMILARITY = 60
PERIODICAL = re.compile(r"czasopism|gazet|periodi|newspaper|laikra|žurnal|journal|serial|zeitschrift|zeitung|revue|"
                        r"magazine|tijdschrift|folyóirat|časopis|noviny|lehti", re.I)

PREFIX = """PREFIX dc: <http://purl.org/dc/elements/1.1/>
PREFIX ore: <http://www.openarchives.org/ore/terms/>
PREFIX edm: <http://www.europeana.eu/schemas/edm/>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
"""


def _main_title(t):
    """'אונזער וועג : ארטאדאקסיש וואכענבלאט' -> 'אונזער וועג'; also cuts at '. ' and ' / '."""
    return re.split(r"\s+[:/=]\s*|\.\s+|\s*;\s+", t or "", maxsplit=1)[0].strip(" .")


def _years(dates):
    ys = sorted({int(y) for d in dates for y in re.findall(r"1[5-9]\d\d|20\d\d", d)})
    return set(range(ys[0], ys[-1] + 1)) if ys and ys[-1] - ys[0] < 200 else set(ys)


class Europeana(Connector):
    id = "europeana"
    name = "Europeana"
    kind = "digital"
    homepage = "https://www.europeana.eu"

    def __init__(self):
        self._labels = {}

    def _sparql(self, query):
        body = fetch(self.id, ENDPOINT, {"query": query}, headers=HEADERS, delay=1.5, max_age_days=30, timeout=60)
        try:
            return json.loads(body)["results"]["bindings"]
        except (ValueError, KeyError):
            # a challenge page instead of results: report it as a failed source, never retry around it
            raise FetchError(self.id, 403, "Europeana's endpoint asked for a browser check") from None

    def search(self, query: Query) -> list[Hit]:
        forms = [normalize_title(_main_title(t)) for t in query.all_titles() if t and is_hebrew_script(t)]
        forms = [f for f in dict.fromkeys(forms) if f]
        hits = []
        for form in forms:
            try:
                hits = self._search_form(form)
            except FetchError:
                # SPARQL down or challenged: the keyed search API, if a key is set up
                key = get_api_key("europeana")
                if not key:
                    raise
                hits = self._search_api(form, key)
            if hits:
                break
        return hits

    def _search_api(self, form, key):
        """The same search through Europeana's Search API (records already carry
        the library name and link, so one request is enough)."""
        words = [w for w in (strip_article(form) or form).split() if len(w) >= 2][:MAX_WORDS]
        if not words:
            return []
        body = fetch(self.id + "_api", SEARCH_API,
                     {"query": " AND ".join(f'title:"{w}"' for w in words), "rows": 100, "profile": "standard"},
                     headers={"X-Api-Key": key}, delay=1.0, max_age_days=30, timeout=60)
        groups = {}
        for it in json.loads(body).get("items", []):
            t = next((x for x in it.get("title", []) if is_hebrew_script(x)), "")
            url = (it.get("edmIsShownAt") or [""])[0]
            if not t or not url:
                continue
            key_t = normalize_title(_main_title(t))
            g = groups.setdefault(key_t, {"title": _main_title(t), "libs": {}})
            g["libs"].setdefault((it.get("dataProvider") or ["Europeana"])[0], []).append(
                (url, (it.get("rights") or [""])[0], {"dates": set(it.get("year") or []), "types": set()}))
        ranked = sorted(((similarity(form, k), k) for k in groups), reverse=True)
        hits = []
        for sim, k in ranked[:MAX_GROUPS]:
            if sim >= MIN_GROUP_SIMILARITY:
                hits.extend(self._hit(groups[k], lib, links) for lib, links in groups[k]["libs"].items())
        return hits     # no type information here: hits stay "item", which the matcher treats neutrally

    def _search_form(self, form):
        words = [w for w in (strip_article(form) or form).split() if len(w) >= 2][:MAX_WORDS]
        if not words:
            return []
        expr = " AND ".join('"%s"' % w.replace('"', "").replace("'", "") for w in words)
        rows = self._sparql(PREFIX + "SELECT ?p ?t ?date ?type ?agg WHERE { ?p dc:title ?t . ?t bif:contains '%s' . "
                            "?p ore:proxyIn ?agg . OPTIONAL { ?p dc:date ?date } OPTIONAL { ?p dc:type ?type } } "
                            "LIMIT %d" % (expr, MAX_ITEMS))
        # group the items by main title; keep the groups whose title is close to the query
        groups = {}
        for r in rows:
            t = r["t"]["value"]
            if not is_hebrew_script(t):
                continue
            key = normalize_title(_main_title(t))
            g = groups.setdefault(key, {"title": _main_title(t), "items": {}})
            item = g["items"].setdefault(r["agg"]["value"], {"dates": set(), "types": set()})
            if "date" in r:
                item["dates"].add(r["date"]["value"])
            if "type" in r:
                item["types"].add(r["type"]["value"])
        ranked = sorted(((similarity(form, k), k) for k in groups), reverse=True)
        keep = [k for s, k in ranked if s >= MIN_GROUP_SIMILARITY][:MAX_GROUPS]
        if not keep:
            return []
        aggs = [a for k in keep for a in list(groups[k]["items"])[:40]]
        info = {}
        for i in range(0, len(aggs), 40):
            batch = " ".join(f"<{a}>" for a in aggs[i:i + 40])
            for r in self._sparql(PREFIX + "SELECT ?agg ?prov ?url ?rights WHERE { VALUES ?agg { %s } "
                                  "?agg edm:dataProvider ?prov ; edm:isShownAt ?url . "
                                  "OPTIONAL { ?agg edm:rights ?rights } }" % batch):
                info[r["agg"]["value"]] = (r["prov"]["value"], r["url"]["value"], r.get("rights", {}).get("value", ""))
        self._load_labels({p for p, _, _ in info.values()})
        hits = []
        for k in keep:
            g = groups[k]
            by_lib = {}
            for agg in g["items"]:
                if agg in info:
                    prov, url, rights = info[agg]
                    by_lib.setdefault(prov, []).append((url, rights, g["items"][agg]))
            for prov, links in by_lib.items():
                hits.append(self._hit(g, self._labels.get(prov, "Europeana"), links))
        return hits

    def _load_labels(self, provs):
        need = [p for p in provs if p not in self._labels]
        if not need:
            return
        rows = self._sparql(PREFIX + "SELECT ?prov ?l WHERE { VALUES ?prov { %s } ?prov skos:prefLabel ?l }"
                            % " ".join(f"<{p}>" for p in need))
        for r in rows:
            lang = r["l"].get("xml:lang", "")
            if lang == "en" or r["prov"]["value"] not in self._labels:
                self._labels[r["prov"]["value"]] = r["l"]["value"]

    def _hit(self, g, library, links):
        dates = {d for *_, it in links for d in it["dates"]}
        types = {t for *_, it in links for t in it["types"]}
        years = _years(dates)
        n = len(links)
        url = links[0][0]
        off = offline(url)
        if n > 1 and not off:
            # many issues: Europeana's own search for this title at this library
            url = ("https://www.europeana.eu/en/search?query=" + quote(f'title:"{g["title"]}"')
                   + "&qf=" + quote(f'DATA_PROVIDER:"{library}"'))
        span = f"{min(years)}–{max(years)}" if len(years) > 1 else (str(min(years)) if years else "")
        holdings = f"{n} item{'s' if n != 1 else ''} in Europeana" + (f", {span}" if span else "")
        if off:
            library, holdings = off[0], f"{holdings}; {off[1]}"
        periodical = any(PERIODICAL.search(t) for t in types)
        return Hit(source=self.id, institution=self.name, title=g["title"], title_original=g["title"],
                   dates=span, years=years, location=library, holdings=holdings, physical=False,
                   digital=DigitalStatus.ONSITE_ONLY if off else DigitalStatus.OPEN, url=url,
                   record_id=links[0][0], record_type="periodical" if periodical else "item", flags=["no_place_data"],
                   raw={"pub_start": min(years) if years else "", "items": n, "types": sorted(types)[:3]})
