"""Holdings search -- public beta web tool.

  HOLDINGS_WEB_USER=... HOLDINGS_WEB_PASSWORD=... \\
      venv/bin/uvicorn holdings_search.web.app:app --port 8000

Two ways in, one search:
  * Visit planner (researchers): where nearby can I see these titles, which
    library has the most of them, and what can I read online instead?
  * Collection comparison (librarians): for each title, who else in the
    region holds it and is it digitized -- for weeding, redundancy checks
    and acquisition decisions.

The whole site is behind HTTP Basic auth when HOLDINGS_WEB_PASSWORD is set
(always set it on a public server).
"""

import base64
import datetime
import io
import os
import secrets
import time
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ..compare import adds, run_years
from ..hebdate import parse_user_year
from ..connectors import list_connectors, miles_between
from ..report import ACCEPT, REVIEW, SHORT, best_link, data_note, digital_status, fmt_date, platform_of, summarize
from . import jobs
from .inputs import MAX_ROWS, parse_upload, query_from_fields
from ..suggest import suggest
from ..coverage import covers, years_held

HERE = Path(__file__).parent
app = FastAPI(title="Jewish Periodicals Holdings Search (beta)", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


@app.on_event("startup")
def _warm_suggestions():
    """Load the title lists for "Did you mean...?" in the background (about 2 s)."""
    import threading
    from ..suggest import _load
    threading.Thread(target=_load, daemon=True).start()

# Third-party scrapers stay out of the beta unless their providers agree.
EXCLUDED = {"worldcat_parsebot"}

CENTERS = {
    "boston": ("Boston / Waltham", 42.3660, -71.2595),
    "providence": ("Providence", 41.8240, -71.4128),
    "newhaven": ("New Haven", 41.3083, -72.9279),
    "newyork": ("New York", 40.7484, -73.9857),
    "princeton": ("Princeton", 40.3573, -74.6672),
    "philadelphia": ("Philadelphia", 39.9526, -75.1652),
    "washington": ("Washington, D.C.", 38.8899, -77.0091),
    "ithaca": ("Ithaca", 42.4440, -76.5019),
    "jerusalem": ("Jerusalem", 31.7767, 35.1972),
}

# US ZIP code -> (lat, lon): Census Bureau ZCTA gazetteer, cut down to zip,lat,lon
# (holdings_search/web/zipcodes.csv; scripts/build_zipcodes.py). Loaded on first use.
ZIP_FILE = HERE / "zipcodes.csv"
_zips = None


def zip_point(z):
    global _zips
    if _zips is None:
        _zips = {}
        if ZIP_FILE.exists():
            for line in ZIP_FILE.read_text("utf-8").splitlines()[1:]:
                code, lat, lon = line.split(",")
                _zips[code] = (float(lat), float(lon))
    return _zips.get((z or "").strip()[:5])


def center_point(center, zip_code=""):
    """-> (label, lat, lon) or None for an unknown ZIP code."""
    if center == "zip":
        pt = zip_point(zip_code)
        return (f"ZIP {zip_code.strip()[:5]}", *pt) if pt else None
    return CENTERS.get(center, CENTERS["boston"])


# Small coloured initials shown beside library names (colours after each institution's own).
BADGES = {
    "brandeis": ("B", "#003478", "#fff"), "harvard": ("HU", "#A51C30", "#fff"), "mit": ("MIT", "#A31F34", "#fff"),
    "bc": ("BC", "#8A100B", "#EAAA00"), "bu": ("BU", "#CC0000", "#fff"), "tufts": ("T", "#3E8EDE", "#fff"),
    "brown": ("Br", "#4E3629", "#fff"), "yale": ("Y", "#00356B", "#fff"), "princeton": ("PU", "#E77500", "#000"),
    "penn": ("Pn", "#011F5B", "#fff"), "nyu": ("NYU", "#57068C", "#fff"), "jts": ("JTS", "#1D4F91", "#fff"),
    "columbia": ("CU", "#B9D9EB", "#002B5C"), "cjh": ("CJH", "#00627A", "#fff"), "nypl": ("NYPL", "#C8102E", "#fff"),
    "cornell": ("C", "#B31B1B", "#fff"), "loc": ("LC", "#002347", "#fff"), "nli_catalog": ("NLI", "#2E5B9A", "#fff"),
    "tau": ("TAU", "#00243D", "#fff"), "bgu": ("BGU", "#003E7E", "#F7A800"),
    "rutgers": ("RU", "#CC0033", "#fff"), "jhu": ("JHU", "#002D72", "#fff"), "ufl": ("UF", "#0021A5", "#FA4616"), "umich": ("UM", "#00274C", "#FFCB05"), "uli": ("ULI", "#0038B8", "#fff"),
}
templates.env.globals["BADGES"] = BADGES
# cache-busting: the stylesheet link carries the file's modification time, so browsers fetch a
# new copy after each deploy instead of keeping an old one
templates.env.globals["asset_v"] = lambda name: int((HERE / "static" / name).stat().st_mtime)


# ---------------------------------------------------------------- auth

def _password():
    """HOLDINGS_WEB_PASSWORD, or the contents of the file named by
    HOLDINGS_WEB_PASSWORD_FILE (a Docker secret) -- a file is passed through
    untouched, so passwords containing $ or quotes work."""
    path = os.environ.get("HOLDINGS_WEB_PASSWORD_FILE")
    if path:
        try:
            return Path(path).read_text(encoding="utf-8").rstrip("\r\n")
        except OSError:
            return "\x00unreadable-password-file"     # fail closed: nobody can log in
    return os.environ.get("HOLDINGS_WEB_PASSWORD")


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    user, pw = os.environ.get("HOLDINGS_WEB_USER", "beta"), _password()
    if pw and not request.url.path.startswith("/static/"):
        header = request.headers.get("authorization", "")
        ok = False
        if header.lower().startswith("basic "):
            try:
                u, _, p = base64.b64decode(header[6:]).decode().partition(":")
                ok = secrets.compare_digest(u, user) and secrets.compare_digest(p, pw)
            except Exception:
                ok = False
        if not ok:
            return Response("Authentication required", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="Holdings search beta"'})
    return await call_next(request)


# ---------------------------------------------------------------- sources

def libraries():
    """Physical-holdings sources with a location (incl. Brandeis)."""
    return [c for c in list_connectors(available_only=True)
            if c.kind in ("physical", "both") and getattr(c, "lat", None) is not None and c.id not in EXCLUDED]


def digital_sources():
    return [c for c in list_connectors(available_only=True)
            if (c.kind == "digital" or getattr(c, "lat", None) is None) and c.id not in EXCLUDED]


def lib_name(c):
    return SHORT.get(c.id) or c.name.replace(" University Library", "").replace(" Libraries", "").replace(" Library", "")


def choose_sources(point, radius, my_library, include_digital, include_israel, picked):
    _, lat, lon = point
    libs = []
    for c in libraries():
        d = miles_between(lat, lon, c.lat, c.lon)
        far = d > 1500
        if (picked and c.id in picked) or (not picked and ((d <= radius) or (far and include_israel))) \
                or c.id == my_library:
            libs.append(c.id)
    digital = [c.id for c in digital_sources()] if include_digital else []
    # NLI's catalog links scans on many platforms (its own, HebrewBooks, Otzar...):
    # search it for digital copies even when Israeli libraries aren't selected.
    # Its physical holdings only count when it is among `libs`.
    if include_digital and "nli_catalog" not in libs:
        digital.append("nli_catalog")
    # Florida's catalog lists its own free scans (University of Florida Digital Collections):
    # search it for those too, though Gainesville is outside most radii
    if include_digital and "ufl" not in libs:
        digital.append("ufl")
    return libs, digital


# ---------------------------------------------------------------- pages

@app.get("/", response_class=HTMLResponse)
@app.get("/index.html", response_class=HTMLResponse, include_in_schema=False)   # Apache's DirectoryIndex
@app.get("/index.php", response_class=HTMLResponse, include_in_schema=False)
def index(request: Request):
    return templates.TemplateResponse(request, "index.html", index_context())


def index_context():
    libs = sorted(libraries(), key=lambda c: c.name.removeprefix("The ").lower())
    centers = dict(sorted(CENTERS.items(), key=lambda kv: kv[1][0]))
    return {"centers": centers, "libraries": [(c.id, lib_name(c), c.name) for c in libs], "max_rows": MAX_ROWS,
            "zip_ok": ZIP_FILE.exists()}


ROBOTS = """User-agent: *
Disallow: /jobs/
Disallow: /search
"""


@app.get("/robots.txt", include_in_schema=False)
def robots():
    # the four public pages may be indexed; results pages and searches may not (each search
    # reaches dozens of catalogs, and results belong to whoever ran them)
    return Response(ROBOTS, media_type="text/plain")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    # browsers ask for /favicon.ico regardless of the <link>; send the SVG
    return RedirectResponse("/static/favicon.svg", status_code=301)


@app.get("/about", response_class=HTMLResponse)
def about(request: Request):
    return templates.TemplateResponse(request, "about.html", {})


@app.get("/guide", response_class=HTMLResponse)
def guide(request: Request):
    return templates.TemplateResponse(request, "guide.html", {"max_rows": MAX_ROWS})


@app.get("/sources", response_class=HTMLResponse)
def sources(request: Request):
    return templates.TemplateResponse(request, "sources.html", sources_context())


def sources_context():
    libs = sorted(libraries(), key=lambda c: c.name.removeprefix("The ").lower())
    rows = [(c.name, type(c).__name__, catalog_home(c)) for c in libs]
    return {"libraries": rows,
            "digital": [(c.name, c.homepage, DIGITAL_NOTES.get(c.id, ""))
                        for c in sorted(digital_sources(), key=lambda c: c.name.lower())]}


# The four public pages, also written out as plain files by build_static.py so the web
# server can serve them without the app: path -> (file name, template, context function)
PUBLIC_PAGES = {"/": ("index.html", "index.html", lambda: index_context()),
                "/about": ("about.html", "about.html", dict),
                "/guide": ("guide.html", "guide.html", lambda: {"max_rows": MAX_ROWS}),
                "/sources": ("sources.html", "sources.html", lambda: sources_context())}


# How each digital source is searched, for the Libraries & sources page
# Each library's public catalog, linked from the Libraries and sources page
CATALOGS = {"yale": "https://search.library.yale.edu", "princeton": "https://catalog.princeton.edu",
            "umich": "https://search.lib.umich.edu/catalog", "penn": "https://find.library.upenn.edu",
            "columbia": "https://clio.columbia.edu", "cornell": "https://catalog.library.cornell.edu",
            "loc": "https://catalog.loc.gov", "cjh": "https://search.cjh.org",
            "uli": "https://uli.nli.org.il/discovery/search?vid=972NNL_ULI_C:MAIN"}


def catalog_home(c):
    if getattr(c, "primo_base", None) and getattr(c, "primo_vid", None):
        return f"{c.primo_base}/discovery/search?vid={c.primo_vid}"
    return CATALOGS.get(c.id) or c.homepage


DIGITAL_NOTES = {
    "nli": "Searched live through NLI's Search API, in Hebrew script; also finds NLI's links to scans on other "
           "platforms (HebrewBooks, Otzar HaHochma and others).",
    "jpress": "About 2,400 digitized newspapers and periodicals. Matched against NLI's published title list (the "
              "site blocks automated searches); titles marked with a lock are readable only at NLI.",
    "iyp": "About 1,000 Yiddish periodicals indexed article by article. Matched against the index's published list; "
           "for about 380 of them the index's own pages link to scans elsewhere (Internet Archive, HathiTrust, "
           "JPress, and Lithuanian, Polish, Ukrainian and Finnish digital libraries), and those links are shown under "
           "the site that holds them. The article records themselves are in NLI's catalog, which blocks automated "
           "searches, so they are not searched.",
    "europeana": "The EU aggregator of digitized library collections — reaches the Lithuanian National Library "
                 "(epaveldas), the Jewish Historical Institute (Warsaw), the Jagiellonian Library, the BnF and others. "
                 "Searched live in Hebrew script. Europeana records rarely give a place, so short titles found only "
                 "there stay unconfirmed.",
    "otzar": "About 160,000 scanned Hebrew volumes, many periodicals; subscription. Matched against its title list, "
             "in Hebrew script.",
    "hathitrust": "Matched by OCLC number, ISSN, LCCN and title against HathiTrust's monthly catalog file, and also "
                  "by the identifiers in the library records that match the search, which finds copies "
                  "catalogued under another title. Volumes still in copyright are search-only.",
    "internet_archive": "Searched live (includes the Yiddish Book Center's and other uploads).",
    "union_list": "Joseph Galron's list of where Jewish periodicals have been digitized (Ohio State University).",
    "niborski": "Eliezer Niborski's list of digitized Yiddish periodicals: about 45 titles from Copenhagen, London, "
                "Paris, Lodz, Warsaw, Montreal, Havana and Buenos Aires, on Gallica, the Royal Danish Library, SOAS, "
                "Yad Vashem and elsewhere. Used with his permission.",
    "hebrewbooks": "HebrewBooks' periodicals section (about 7,400 issues), matched by Hebrew-script title and "
                   "grouped into periodicals by place. HebrewBooks has no public interface: the list was read "
                   "through a third-party scraper (parse.bot) and is refreshed from time to time.",
    "archive_yiddish": "Articles from Yiddish, Hebrew and Jewish periodicals, scanned and free to read: about "
                       "500 articles from about 220 periodicals (Di goldene keyt, Heymish, Di tsukunft…). It holds "
                       "single articles, not runs, so a result lists the issues the articles come from. Matched "
                       "against a list read from the archive's “Source” notes, which are free text; some may be "
                       "misread. Places come from the items' map locations.",
    "loc_newspapers": "The Yiddish and Hebrew newspapers digitized in the Library of Congress's Chronicling America "
                      "(Morgen zshurnal, Yidishes ṭageblaṭ, Der tog, Der Izraeliṭ…), free to read. Matched against "
                      "a title list taken from the loc.gov API, with the number of digitized issues.",
}


@app.get("/search", include_in_schema=False)
def search_get():
    # a reload or retry of the search form's address (e.g. after a dropped connection):
    # back to the form instead of a bare "Method Not Allowed"
    return RedirectResponse("/", status_code=303)


# ---------------------------------------------------------------- limits per visitor
# Kept in memory only (never written to disk) and keyed by IP address: an uploaded list
# can run for a long time and every search reaches dozens of catalogs, so one visitor or
# bot shouldn't be able to fill the queue. A restart forgets them.
LISTS_PER_IP = 2                 # uploaded lists waiting or running at once
TITLES_PER_HOUR = 30             # single-title searches per hour
_lists_by_ip: dict[str, list[str]] = {}
_titles_by_ip: dict[str, list[float]] = {}


def _ip(request):
    return request.client.host if request.client else "?"


def _too_many(request, is_list):
    """A message if this visitor is over a limit, else None."""
    ip, now = _ip(request), time.time()
    if is_list:
        live = [j for j in _lists_by_ip.get(ip, []) if (jobs.get_job(j) or {}).get("status") in ("queued", "running")]
        _lists_by_ip[ip] = live
        if len(live) >= LISTS_PER_IP:
            return (f"You already have {len(live)} lists searching. Please wait for one of them to finish, "
                    "then upload the next.")
    else:
        recent = [t for t in _titles_by_ip.get(ip, []) if now - t < 3600]
        _titles_by_ip[ip] = recent
        if len(recent) >= TITLES_PER_HOUR:
            return "Too many searches from your address in the last hour. Please try again in a few minutes."
    for d in (_lists_by_ip, _titles_by_ip):     # forget visitors with nothing current
        for k in [k for k, v in d.items() if not v]:
            del d[k]
    return None


@app.post("/search")
async def search(request: Request, mode: str = Form("researcher"), title: str = Form(""),
                 title_original: str = Form(""), place: str = Form(""), dates: str = Form(""),
                 oclc: str = Form(""), issn: str = Form(""), other_titles: str = Form(""), want_year: str = Form(""),
                 want_vol: str = Form(""), center: str = Form("boston"),
                 radius: int = Form(250), my_library: str = Form(""), zip_code: str = Form(""), include_digital: str = Form(""),
                 include_israel: str = Form(""), upload: UploadFile | None = File(None)):
    form = await request.form()
    picked = set(form.getlist("libs"))
    warnings = []
    is_list = upload is not None and bool(upload.filename)
    if (busy := _too_many(request, is_list)):
        return templates.TemplateResponse(request, "error.html", {"message": busy}, status_code=429)
    if is_list:
        try:
            queries, warnings = parse_upload(upload.filename, await upload.read())
        except Exception as e:
            return templates.TemplateResponse(request, "error.html", {"message": f"Could not read the file: {e}"},
                                              status_code=400)
    else:
        q = query_from_fields(title, title_original, place=place, dates=dates, oclc=oclc, issn=issn,
                              other_titles=other_titles, ref="1", single_year_is_held=True)
        queries = [q] if q else []
    if not queries:
        return templates.TemplateResponse(request, "error.html", {"message": "Enter a title or upload a list."},
                                          status_code=400)
    point = center_point(center, zip_code)
    if point is None:
        return templates.TemplateResponse(request, "error.html", {
            "message": f"Unknown US ZIP code “{zip_code}”. Enter five digits, or pick a city instead."}, status_code=400)
    libs, digital = choose_sources(point, max(10, min(radius, 1000)), my_library, include_digital,
                                   include_israel, picked)
    # "Looking for a particular issue?": never changes the search, only marks which holdings cover it
    num = lambda v: int(m.group()) if (m := __import__("re").search(r"\d{1,4}", v or "")) else None
    wy = sorted(parse_user_year(want_year))          # "1918", or a Hebrew year: 'תרע"ח', 5678, 678 -> [1917, 1918]
    want = {"year": (wy[0] if len(wy) == 1 else wy) if wy else None, "vol": num(want_vol),
            "year_label": (want_year or "").strip() if wy else ""}
    params = {"mode": mode, "center": center, "center_point": list(point), "want": want, "radius": radius, "my_library": my_library, "libs": libs,
              "digital": digital, "sources": libs + digital, "warnings": warnings,
              "label": upload.filename if upload is not None and upload.filename else (title or title_original)}
    job_id = jobs.create_job(queries, params)
    if is_list:
        _lists_by_ip.setdefault(_ip(request), []).append(job_id)
    else:
        _titles_by_ip.setdefault(_ip(request), []).append(time.time())
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.get("/jobs/{job_id}/status")
def job_status(job_id: str):
    job = jobs.get_job(job_id)
    return JSONResponse(job or {"error": "not found"}, status_code=200 if job else 404)


@app.post("/jobs/{job_id}/cancel")
def job_cancel(job_id: str):
    jobs.cancel_job(job_id)
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(request: Request, job_id: str):
    job = jobs.get_job(job_id)
    if not job:
        return templates.TemplateResponse(request, "error.html", {"message":
            f"No such search. Searches are deleted {jobs.RETENTION_DAYS} days after they were made, "
            "so this one may have expired: run it again from the search page."}, status_code=404)
    view = build_view(job, jobs.get_items(job_id)) if job["done"] else None
    expires = fmt_date(datetime.date.fromtimestamp(jobs.expires(job["created"])).isoformat())
    return templates.TemplateResponse(request, "job.html", {"job": job, "view": view, "centers": CENTERS,
                                                            "expires": expires})


@app.get("/jobs/{job_id}/export.xlsx")
def export(request: Request, job_id: str):
    job = jobs.get_job(job_id)
    if not job:
        return Response(status_code=404)
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    scheme = "http" if host.startswith(("localhost", "127.0.0.1")) else "https"
    data = export_xlsx(build_view(job, jobs.get_items(job_id)), job, f"{scheme}://{host}/jobs/{job_id}" if host else "")
    return StreamingResponse(io.BytesIO(data), headers={"Content-Disposition": f'attachment; filename="holdings-{job_id}.xlsx"'},
                             media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- results

def build_view(job, items):
    p = job["params"]
    label, lat, lon = p.get("center_point") or CENTERS.get(p["center"], CENTERS["boston"])
    conn = {c.id: c for c in libraries()}
    libs = [conn[i] for i in p["libs"] if i in conn]
    lib_ids = {c.id for c in libs}
    my = p.get("my_library") or ""
    dist = {c.id: miles_between(lat, lon, c.lat, c.lon) for c in libs}
    by_lib = {c.id: {"id": c.id, "name": lib_name(c), "full_name": c.name, "miles": round(dist[c.id]),
                     "lat": c.lat, "lon": c.lon, "homepage": c.homepage, "held": [], "possible": []} for c in libs}
    titles = []
    for it in items:
        q, sources = it["query"], it["sources"]
        wy, wv = (p.get("want") or {}).get("year"), (p.get("want") or {}).get("vol")
        row = {"n": it["idx"] + 1, "title": q["title"], "title_original": q["title_original"], "place": q["place"],
               "years": "–".join(str(y) for y in (q["start_year"], q["end_year"]) if y)
               or ", ".join(str(y) for y in sorted(q.get("held_years") or [])), "pending": sources is None}
        if sources is None:
            titles.append(row)
            continue
        held, holdings_text, digital, possible = summarize(sources, lib_ids)
        links = {}
        for sid in lib_ids:
            cands = [h for h in sources.get(sid, {}).get("hits", []) if h["physical"] and h["score"] >= REVIEW]
            best = max(cands, key=lambda h: (bool(h.get("url")), h["score"]), default=None)
            if best is not None:
                links[sid] = {"url": best.get("url", ""), "found": best["title"], "score": best["score"],
                              "call": best.get("call_number", "")}
        for sid in lib_ids:
            for h in sources.get(sid, {}).get("hits", []):
                if not h["physical"] or h["score"] < REVIEW:
                    continue
                entry = {"n": row["n"], "title": q["title"] or q["title_original"], "found_title": h["title"],
                         "call_number": h["call_number"], "location": h["location"], "holdings": h["holdings"],
                         "url": h["url"], "score": h["score"], "institution": h["institution"],
                         "asof": data_note(h), "wild": "wildcard" in (h.get("flags") or []),
                         "want": covers(h["holdings"], wy, wv) if (wy or wv) else None}
                (by_lib[sid]["held"] if h["score"] >= ACCEPT else by_lib[sid]["possible"]).append(entry)
        held_confident = {sid: m for sid, m in held.items() if m != "?"}
        # Holdings against holdings: yours from the uploaded list, else your library's catalog statement
        mine_text, mine_from = (q.get("holdings") or "").strip(), "your list"
        if not mine_text and my and held_confident.get(my):
            mine_text, mine_from = " ; ".join(holdings_text.get(my, [])), by_lib[my]["name"] if my in by_lib else ""
        run = run_years(q.get("start_year"), q.get("end_year"))
        fills = {}
        if mine_text:
            for sid in held:
                if sid != my and held[sid] != "?" and holdings_text.get(sid):
                    a = adds(mine_text, " ; ".join(holdings_text[sid]), run)
                    if a is not None:
                        fills[sid] = a["text"]
        # my library's electronic access (licensed e-resources, e.g. Otzar/Kotar records)
        mine_online = next((h for h in sources.get(my, {}).get("hits", [])
                            if not h["physical"] and h["score"] >= ACCEPT
                            and h["digital"] in ("OPEN", "RESTRICTED", "ONSITE_ONLY")), None) if my else None
        others = [sid for sid in held_confident if sid != my]
        near_others = [sid for sid in others if dist.get(sid, 9999) <= p["radius"]]
        row.update({
            "held": sorted(((by_lib[sid]["name"], m, round(dist[sid]), sid) for sid, m in held.items()),
                       key=lambda x: (x[1] == "?", x[2])),
            "links": links,
            # what each library holds (volumes/issues/years), where its catalog says
            "holdings": {sid: _holdings_line(holdings_text.get(sid, []), whole=(sid == "uli")) for sid in held},
            "want": {sid: covers(" ; ".join(holdings_text.get(sid, [])), wy, wv) for sid in held} if (wy or wv) else {},
            # found only by the wildcard fallback (one title word shortened): say so
            "wild": {sid: any("wildcard" in (h.get("flags") or []) for h in sources.get(sid, {}).get("hits", [])
                              if h["score"] >= REVIEW) for sid in held},
            # "CJH catalog export, 20 Nov 2026" where a library's match came from a saved export
            "asof": {sid: next((data_note(h) for h in sources.get(sid, {}).get("hits", []) if data_note(h)), "")
                     for sid in held},
            "n_others": len(near_others), "mine": held_confident.get(my, ""),
            "mine_online": ({"url": mine_online.get("url", ""), "what": mine_online.get("location") or "e-resource"}
                            if mine_online else None),
            "unique": bool(my) and not near_others and not any(m == "?" for s, m in held.items() if s != my),
            "digital_status": digital_status(digital, possible, ""),
            "digital": _dedupe([(d[0] + (" (search-only)" if d[2] else " (subscription)" if d[1] == "RESTRICTED" else ""),
                                 d[3], d[4], _access(d)) for d in digital], wy, wv, mine_text, run,
                               run or _catalog_run(sources)),
            "possible_digital": _dedupe([(d[0], d[3], d[4], _access(d)) for d in possible],
                                        known_run=run or _catalog_run(sources)),
            "online_counts": _online_counts(digital, possible, run or _catalog_run(sources)),
            "best_link": best_link(digital),
            "mine_holdings": {"text": _holdings_line([mine_text]), "from": mine_from} if mine_text else None,
            "fills": fills,
            "errors": [SHORT.get(k, k) for k, v in sources.items() if v.get("error")],
        })
        titles.append(row)
    # one row per title per library, best match first
    for b in by_lib.values():
        for k in ("held", "possible"):
            seen, keep = set(), []
            for e in sorted(b[k], key=lambda e: -e["score"]):
                key = (e["n"], e["call_number"], e["location"])
                if key not in seen:
                    seen.add(key)
                    keep.append(e)
            b[k] = sorted(keep, key=lambda e: e["n"])
        b["n_titles"] = len({e["n"] for e in b["held"]})
        b["n_possible"] = len({e["n"] for e in b["possible"]} - {e["n"] for e in b["held"]})
    lib_list = sorted(by_lib.values(), key=lambda b: (-b["n_titles"], b["miles"]))
    held_libs = [b for b in lib_list if b["n_titles"]]
    maybe_libs = [b for b in lib_list if not b["n_titles"] and b["n_possible"]]
    done = [t for t in titles if not t["pending"]]
    stats = {
        "titles": len(titles), "searched": len(done),
        "held_somewhere": sum(1 for t in done if any(m != "?" for _, m, _, _ in t["held"])),
        "online": sum(1 for t in done if t["digital_status"] == "Open online"),
        "subscription": sum(1 for t in done if t["digital_status"] == "Subscription"),
        "search_only": sum(1 for t in done if t["digital_status"] == "Search-only scan"),
        "unique": sum(1 for t in done if t.get("unique")),
        "compared": sum(1 for t in done if t.get("mine_holdings")),
        "gaps_filled": sum(1 for t in done if any(t.get("fills", {}).values())
                           or any(d.get("fills") for d in t.get("digital", []))),
        "widely": sum(1 for t in done if t.get("n_others", 0) >= 5),
        # single-title searches: count libraries, not titles
        "n_libraries": len(held_libs), "n_maybe_libraries": len(maybe_libs),
        "nearest": f"{held_libs and min(held_libs, key=lambda b: b['miles'])['name']}",
        "nearest_miles": min((b["miles"] for b in held_libs), default=None),
        "status": done[0]["digital_status"] if done else "",
    }
    # One title, nothing anywhere (not even an unconfirmed match): most often a spelling problem,
    # since catalogs look up exact words. Offer close spellings from the local title lists.
    # one-title search: the fields to refill the form with ("Edit this search")
    first = items[0]["query"] if len(items) == 1 else None
    edit = {k: (first.get(k) or "") for k in ("title", "title_original", "place", "oclc", "issn")} if first else None
    if first:
        years = sorted(first.get("held_years") or [])
        edit["dates"] = ("–".join(str(y) for y in (first.get("start_year"), first.get("end_year")) if y)
                         + ("-" if first.get("start_year") and not first.get("end_year") else "")) or ", ".join(map(str, years))
        edit["other_titles"] = " | ".join(first.get("other_titles") or [])
        w = p.get("want") or {}
        edit["want_year"], edit["want_vol"] = w.get("year") or "", w.get("vol") or ""
    nothing = None
    if len(done) == 1 and not any((done[0]["held"], done[0]["digital"], done[0]["possible_digital"])):
        t = done[0]
        q = next((it["query"] for it in items), {})
        nothing = {"suggestions": suggest(t["title"], t["title_original"]),
                   "keep": edit,
                   "failed": [r["name"] for r in source_status(p["sources"], items)["rows"] if r["failed"]]}
    return {"titles": titles, "libraries": lib_list, "center": {"label": label, "lat": lat, "lon": lon},
            "nothing": nothing, "edit": edit, "want": _want_view(p.get("want"), titles),
            "source_status": source_status(p["sources"], items),
            "radius": p["radius"], "my_library": my, "my_name": by_lib[my]["name"] if my in by_lib else "",
            "mode": p.get("mode", "researcher"), "stats": stats, "digital_on": bool(p.get("digital"))}


def _friendly(err):
    e = err.lower()
    if "rate limit" in e or "429" in e:
        return "too many requests — the source asked us to slow down"
    if "connect failed" in e or "connectionerror" in e or "connection lost" in e or "name resolution" in e:
        return "couldn't connect"
    if "timeout" in e or "timed out" in e:
        return "didn't answer in time"
    if "http 5" in e:
        return "the source's server had an error"
    if "http 4" in e:
        return "the source refused the request"
    return err[:120]


def source_status(source_ids, items):
    """Per source: how many titles it answered, how many failed and why --
    so a blank result can be told apart from a source that never answered."""
    from ..connectors import get_connector
    rows = []
    for sid in source_ids:
        try:
            name = SHORT.get(sid) or get_connector(sid).name
        except KeyError:
            name = sid
        ok = failed = hits = 0
        reasons, kinds = {}, {}          # data kind ("live" or a list's name) -> dates
        for it in items:
            r = (it["sources"] or {}).get(sid)
            if r is None:
                continue
            if r.get("error"):
                failed += 1
                why = _friendly(r["error"])
                reasons[why] = reasons.get(why, 0) + 1
            else:
                ok += 1
                hits += sum(1 for h in r["hits"] if h["score"] >= ACCEPT)
            if r.get("as_of"):
                kinds.setdefault(r.get("data") or "live", set()).add(r["as_of"])
        def when(ds):
            d = sorted(ds)
            return fmt_date(d[0]) + (f" – {fmt_date(d[-1])}" if len(d) > 1 else "")
        data = "; ".join([f"{k}, {when(v)}" for k, v in sorted(kinds.items()) if k != "live"]
                         + ([f"live, searched {when(kinds['live'])}"] if "live" in kinds else []))
        rows.append({"id": sid, "name": name, "ok": ok, "failed": failed, "matches": hits, "data": data,
                     "reasons": sorted(reasons.items(), key=lambda kv: -kv[1])})
    rows.sort(key=lambda r: (-r["failed"], r["name"]))
    return {"rows": rows, "n_failed_sources": sum(1 for r in rows if r["failed"]),
            "not_searched": ["WorldCat"]}


def _want_view(want, titles):
    """{'label': 'v. 23, 1918', 'n_yes': libraries whose holdings cover it} or None."""
    want = want or {}
    if not (want.get("year") or want.get("vol")):
        return None
    y = want.get("year")
    ylabel = "/".join(str(v) for v in y) if isinstance(y, list) else str(y or "")
    if want.get("year_label") and want["year_label"] != ylabel:
        ylabel = f"{want['year_label']} ({ylabel})"          # 'תרע"ח (1917/1918)'
    label = ", ".join(x for x in ((f"v. {want['vol']}" if want.get("vol") else ""), ylabel) if x)
    done = [t for t in titles if not t.get("pending")]
    yes = {sid for t in done for sid, ok in (t.get("want") or {}).items() if ok}
    online = sum(1 for t in done for d in t.get("digital", []) if d.get("want"))
    return {"label": label, "n_yes": len(yes), "n_online": online, "year": want.get("year"), "vol": want.get("vol")}


def _holdings_line(texts, limit=220, whole=False):
    """One library's holdings statements -> one short line, oldest first
    (Columbia lists each volume separately, in no order). whole: keep each statement
    in one piece (the Israel Union List's "Library: statement" entries)."""
    import re
    if whole:
        line = " · ".join(dict.fromkeys(t.strip() for t in texts if t.strip()))
        return line if len(line) <= limit * 2 else line[:limit * 2].rsplit(" · ", 1)[0] + " · …"
    parts = list(dict.fromkeys(p.strip() for t in texts for p in t.split(";") if p.strip()))
    year = lambda p: int(m.group()) if (m := re.search(r"1[5-9]\d\d|20\d\d", p)) else 9999
    parts.sort(key=year)
    line = "; ".join(parts)
    return line if len(line) <= limit else line[:limit].rsplit(";", 1)[0] + "; …"


def _catalog_run(sources):
    """The run (set of years) the libraries' confirmed records agree on, e.g. "1914-1939", or None.
    Open runs ("1945-") and records without a closed range don't count."""
    import re
    from collections import Counter
    runs = Counter()
    for res in sources.values():
        for h in res.get("hits", []):
            if h["physical"] and h["score"] >= ACCEPT:
                m = re.search(r"\b(1[5-9]\d\d|20\d\d)\s*[-–]\s*(1[5-9]\d\d|20\d\d)\b", h.get("dates") or "")
                if m and int(m.group(1)) <= int(m.group(2)):
                    runs[(int(m.group(1)), int(m.group(2)))] += 1
    if not runs:
        return None
    (start, end), _ = runs.most_common(1)[0]
    return run_years(start, end)


def _online_counts(digital, possible, run):
    """For the Online card: confirmed copies by kind of access, how many cover only part of
    the run (when the run is known and the copy lists its years), and unconfirmed ones."""
    by_platform = {}
    for d in digital:                       # (platform, access, search_only, url, holdings, score)
        by_platform.setdefault(d[0], []).append(d)
    out = {"copies": len(by_platform), "free": 0, "subscription": 0, "search_only": 0, "onsite": 0,
           "partial": 0, "whole": 0, "run": f"{min(run)}–{max(run)}" if run else "",
           "unconfirmed": len({d[0] for d in possible} - set(by_platform))}
    for copies in by_platform.values():
        if any(d[1] == "OPEN" and not d[2] for d in copies):
            out["free"] += 1
        elif any(d[1] == "RESTRICTED" and not d[2] for d in copies):
            out["subscription"] += 1
        elif any(d[2] for d in copies):
            out["search_only"] += 1
        else:
            out["onsite"] += 1
        if run:
            years = set().union(*(years_held(d[4]) or set() for d in copies))
            if years:
                out["whole" if run <= years else "partial"] += 1
    return out


def _access(d):
    """A digital hit tuple (platform, access, search_only, url, holdings, score) -> how it can be read."""
    if d[2]:
        return "search-only"
    return {"OPEN": "free", "RESTRICTED": "subscription", "ONSITE_ONLY": "on site only"}.get(d[1], "")


def _run_cover(hold, run):
    """'whole run' / 'part of the run' when the run is known and the copy lists its years, else ''."""
    years = years_held(hold) if (run and hold) else None
    return ("whole run" if run <= years else "part of the run") if years else ""


def _dedupe(entries, want_year=None, want_vol=None, mine="", run=None, known_run=None):
    seen, out = set(), []
    for label, url, hold, access in entries:
        if label not in seen:
            seen.add(label)
            a = adds(mine, hold, run) if mine and hold else None
            out.append({"label": label, "url": url, "holdings": hold, "access": access,
                        "covers_run": _run_cover(hold, known_run),
                        "want": covers(hold, want_year, want_vol) if (want_year or want_vol) else None,
                        "fills": a["text"] if a is not None else None})
    return out


def export_xlsx(view, job, page_url=""):
    """The results as a workbook: Search (what was asked), By title, Online (every copy found online),
    By library (every catalog record), Source status."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    p, libs, radius = job["params"], view["libraries"], view["radius"]
    names = {b["id"]: b["name"] for b in libs}
    wb = Workbook()

    def sheet(title, head, first=False):
        w = wb.active if first else wb.create_sheet(title)
        w.title = title
        w.append(head)
        for c in w[1]:
            c.font = Font(bold=True)
        w.freeze_panes = "A2"
        return w

    def link(w, col, url):
        """Make the last row's cell in column `col` (1-based) a clickable link."""
        if url:
            c = w.cell(row=w.max_row, column=col)
            c.hyperlink, c.style = url, "Hyperlink"

    # --- Search: what was searched, so the file explains itself later
    ws = sheet("Search", ["", ""], first=True)
    ws.delete_rows(1)
    created = datetime.date.fromtimestamp(job["created"]).isoformat()
    want = view.get("want")
    rows = [("Search", p.get("label") or ""),
            ("Titles", f"{view['stats']['searched']} of {view['stats']['titles']} searched"
                       + (" (search cancelled)" if job["status"] == "cancelled" else "")),
            ("Searched on", fmt_date(created)),
            ("Libraries within", f"{radius} mi of {view['center']['label']}"),
            ("Your library", view.get("my_name") or "—"),
            ("Particular issue", want["label"] if want else "—"),
            ("Sources searched", f"{len(view['source_status']['rows'])} (see the Source status sheet)"),
            ("Online collections", "included" if view.get("digital_on") else "not searched"),
            ("Results page", page_url),
            ("Results page deleted on", fmt_date(datetime.date.fromtimestamp(jobs.expires(job["created"])).isoformat())),
            ("", ""),
            ("Sheets", "By title: one row per title, one column per library. "
                       "Online: every copy found online, with links. "
                       "By library: every catalog record, with call numbers, holdings and links. "
                       "Source status: which sources answered."),
            ("Library columns", "Y = confirmed, and the library lists what it holds · rec = confirmed record, but no "
                                "holdings listed (ask the library) · for CJH, the partner library that holds it (YIVO, "
                                "Leo Baeck Institute…), or 'multiple' · ? = unconfirmed, a similar record: check it · "
                                "blank = not found")]
    for k, v in rows:
        ws.append([k, v])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    for r in ws.iter_rows():
        if r[0].value == "Results page" and page_url:
            r[1].hyperlink, r[1].style = page_url, "Hyperlink"
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 24, 100
    for r in (len(rows) - 1, len(rows)):
        ws.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")

    # --- By title
    mine = view.get("my_library")
    count_head = (f"Other libraries holding within {radius} mi (not yours)" if mine
                  else f"Libraries holding within {radius} mi")
    head = (["#", "Title", "Hebrew-script title", "Place", "Years"] + [f"{b['name']} ({b['miles']} mi)" for b in libs]
            + [count_head] + (["Held by no other library nearby"] if mine else [])
            + ([f"Particular issue ({want['label']}) listed at"] if want else [])
            + ["Online status", "Online copies by access", "Unconfirmed online matches", "Best online link",
               "Your holdings", "What others add (years/volumes you lack)", "Sources that failed"])
    ws = sheet("By title", head)
    for t in view["titles"]:
        if t["pending"]:
            continue
        marks = {sid: m for _, m, _, sid in t["held"]}
        n_near = sum(1 for _, m, miles, sid in t["held"] if m != "?" and miles <= radius)
        oc = t.get("online_counts") or {}
        by_access = ", ".join(f"{oc[k]} {w}" for k, w in (("free", "free"), ("subscription", "subscription"),
                              ("search_only", "search-only"), ("onsite", "on site only")) if oc.get(k))
        fills = ("; ".join([f"{names.get(sid, sid)}: {txt}" for sid, txt in (t.get("fills") or {}).items() if txt]
                           + [f"{d['label']}: {d['fills']}" for d in t["digital"] if d.get("fills")]))
        row = ([t["n"], t["title"], t["title_original"], t["place"], t["years"]] + [marks.get(b["id"], "") for b in libs]
               + [t["n_others"] if mine else n_near] + (["yes" if t.get("unique") else "no"] if mine else [])
               + (["; ".join(names.get(sid, sid) for sid, ok in (t.get("want") or {}).items() if ok)
                   + ("; " if any(d.get("want") for d in t["digital"]) and any((t.get("want") or {}).values()) else "")
                   + "; ".join(d["label"] for d in t["digital"] if d.get("want"))] if want else [])
               + [t["digital_status"], by_access, len(t["possible_digital"]) or "", t["best_link"] or "",
                  (t.get("mine_holdings") or {}).get("text", ""), fills, ", ".join(t.get("errors") or [])])
        ws.append(row)
        link(ws, head.index("Best online link") + 1, t["best_link"])

    # --- Online: one row per copy
    head = ["#", "Title", "Source", "Access", "Match", "Years / volumes", "Covers", "What it adds to yours"] \
        + (["Has the particular issue"] if want else []) + ["Link"]
    ws = sheet("Online", head)
    for t in view["titles"]:
        if t["pending"]:
            continue
        for k, copies in (("confirmed", t["digital"]), ("unconfirmed", t["possible_digital"])):
            for d in copies:
                src = d["label"].replace(" (search-only)", "").replace(" (subscription)", "")
                ws.append([t["n"], t["title"] or t["title_original"], src, d.get("access", ""), k,
                           d.get("holdings") or "", d.get("covers_run", ""), d.get("fills") or ""]
                          + ([{True: "yes", False: "not listed"}.get(d.get("want"), "")] if want else [])
                          + [d.get("url") or ""])
                link(ws, len(head), d.get("url"))

    # --- By library
    head = ["Library", "Miles", "#", "Title", "Matched record", "Call number", "Location", "Holdings", "Match",
            "Found with a shortened title word"] + (["Has the particular issue"] if want else []) \
        + ["As of (saved list or export)", "Link"]
    ws = sheet("By library", head)
    for b in libs:
        for k in ("held", "possible"):
            for e in b[k]:
                ws.append([b["full_name"], b["miles"], e["n"], e["title"], e["found_title"], e["call_number"],
                           e["location"], e["holdings"], "confirmed" if k == "held" else "unconfirmed",
                           "yes" if e.get("wild") else ""]
                          + ([{True: "yes", False: "not listed"}.get(e.get("want"), "")] if want else [])
                          + [e.get("asof", ""), e["url"] or ""])
                link(ws, len(head), e["url"])

    # --- Source status
    ws = sheet("Source status", ["Source", "Titles answered", "Titles failed", "Confirmed matches", "Data", "Problems"])
    for r in view["source_status"]["rows"]:
        ws.append([r["name"], r["ok"], r["failed"], r["matches"], r.get("data", ""),
                   "; ".join(f"{w} ({n})" for w, n in r["reasons"])])
    ws.append([])
    ws.append(["Not searched: " + ", ".join(view["source_status"]["not_searched"])])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@app.get("/healthz")
def healthz():
    return {"ok": True}


# expose for templates
templates.env.globals["platform_of"] = platform_of
