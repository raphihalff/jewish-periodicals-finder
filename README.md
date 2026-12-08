# דאָס צײַטשריפֿט זוכעניש — A Jewish Periodicals Finder

Find which libraries hold a Yiddish, Hebrew or other Jewish periodical, what they hold, and where it can be read
online, in one search across library catalogs and digital collections. That includes libraries that are not in
WorldCat.

**Use it:** <https://tsaytshriftn.yiddish.nu>

- **One title or a whole list.** Type a title, or upload a CSV/Excel list of up to 300 titles to compare a collection
  with the region, for research trips, weeding, redundancy checks or acquisitions. Results download as a spreadsheet.
- **Both scripts.** Romanized and Hebrew-script titles are searched and compared, with variant titles, Hebrew full
  and defective spellings, and place names in their many forms (Vilna, Wilno, Vilnius, ווילנע).
- **A confidence level for every match**, with a link to the library's own record. Identifiers (OCLC, ISSN, LCCN),
  title, place and years are weighed together; matches that are only similar are marked "unconfirmed".
- **Holdings and digital copies.** Holdings statements are read for years and volumes, including Hebrew dates
  (תרע״ח, 5678), so a particular issue can be looked for. Digital copies are classed as open, subscription or
  search-only.
- **Your own holdings.** Compared with your list or your library's catalog, the results show which libraries or
  scans fill your gaps.

## Sources

- **Library catalogs, searched live:** the Alma libraries with public SRU (Harvard, Yale, Princeton, Penn, Brown,
  MIT, Tufts, Boston University, Boston College, NYU, JTS, Rutgers, Johns Hopkins, Michigan, Florida, Brandeis,
  Tel Aviv, Ben-Gurion, the National Library of Israel and the Israel Union List), Columbia and Cornell (Z39.50),
  the Library of Congress, NYPL and the Center for Jewish History.
- **Digital collections, searched live:** the National Library of Israel, the Internet Archive, Europeana and
  Otzar HaHochma; HathiTrust through its monthly Hathifiles.
- **Saved title lists,** for sites that block automated searches or have no search interface: the Historical
  Jewish Press (JPress), the Index to Yiddish Periodicals, HebrewBooks, the OSU Union List of Digitized Jewish
  Periodicals, Eliezer Niborski's list of digitized Yiddish periodicals and Chronicling America (Library of
  Congress). **These lists are other institutions' data and are not in this repository.** Each has a build script
  in `scripts/` that makes it from a copy you save or download yourself; a source whose list is missing is simply
  skipped. The list for the Sharing is Caring Archive (archive.yiddish.nu) is included.

`CONNECTOR_CANDIDATES.md` lists libraries and collections still to add, and why some can't be.

## How it works

```
holdings_search/
  models.py         Query (what to look for) and Hit (what a source returned)
  normalize.py      titles, places and years in both scripts; romanization and spelling variants
  hebdate.py        Hebrew dates in any form (תשנ״ג, 5753, 753, שנ"ג) to Gregorian years
  matching.py       scores each hit against the query, with plain-language reasons
  coverage.py       reads holdings statements: years and volumes held, missing ones subtracted
  compare.py        which libraries fill the gaps in your holdings
  engine.py         runs the sources in parallel, then follows catalog identifiers to HathiTrust
  report.py         per title: who holds it, digital status, best link
  marc.py           MARC fields, including catalog links to scans (856)
  http.py           shared HTTP session, SQLite response cache, API-key lookup
  connectors/       one module per kind of source (Alma SRU, Z39.50, Primo, NLI, HathiTrust...)
  web/              the web tool: FastAPI app, background search jobs, templates, static page build
scripts/            build the saved title lists and the ZIP-code table; probe catalog endpoints
deploy/             how the public instance is deployed (Docker behind Apache)
tests/              offline tests
```

Matching is deliberately conservative: a confirmed match needs an identifier, or a matching title plus place or
years. Catalog search is literal, so each source is asked for the variants of a title and the answers are merged
and scored.

## Connectors

One module per kind of source, in `holdings_search/connectors/`. Each turns a Query into Hits; the engine scores
them.

| Module | Searches |
|---|---|
| `__init__.py` | The list of sources: every library and collection, with its location and settings |
| `base.py` | Shared base class (including catalog links to scans) |
| `alma_sru.py` | Any Alma library with public SRU: Harvard, Yale, Princeton, Penn, Brown, MIT, Tufts, Boston University, Boston College, NYU, JTS, Rutgers, Johns Hopkins, Michigan, Florida, Brandeis, Tel Aviv, Ben-Gurion and NLI's catalog |
| `uli.py` | The Israel Union List (about 60 Israeli libraries), with each holder's holdings |
| `z3950.py` | Z39.50 catalogs through YAZ: Columbia, Cornell and the Library of Congress |
| `primo_classic.py` | Primo "classic" catalogs (the base for CJH) |
| `cjh.py` | The Center for Jewish History: its catalog export first, the live catalog second |
| `nypl.py` | The NYPL Research Catalog |
| `nli.py` | The National Library of Israel Search API |
| `hathitrust.py` | HathiTrust, through a local index of the monthly Hathifiles |
| `internet_archive.py` | The Internet Archive |
| `europeana.py` | Europeana |
| `otzar.py` | Otzar HaHochma |
| `jpress.py` | The Historical Jewish Press (saved list) |
| `iyp.py` | The Index to Yiddish Periodicals (saved list) |
| `union_list.py` | The OSU Union List of Digitized Jewish Periodicals (saved list) |
| `niborski.py` | Eliezer Niborski's list of digitized Yiddish periodicals (saved list) |
| `loc_newspapers.py` | Chronicling America, Library of Congress (saved list) |
| `archive_yiddish.py` | The Sharing is Caring Archive (saved list) |
| `hebrewbooks_parsebot.py` | HebrewBooks (saved list, made through parse.bot) |
| `worldcat_parsebot.py` | WorldCat through parse.bot (not used by the web tool) |

**Adding a library:** an Alma library with public SRU is one `alma(...)` line in `__init__.py`: its institution
code, Alma pod and coordinates. A Z39.50 catalog is one `Z3950(...)` line. `CONNECTOR_CANDIDATES.md` lists
libraries worth adding.

## Running it

Python 3.12. Columbia and Cornell need YAZ (`zoomsh`) for Z39.50 (`brew install yaz`, `apt install yaz`).

```bash
python -m venv venv
venv/bin/pip install -r requirements.txt -r requirements-dev.txt
venv/bin/python -m pytest tests
venv/bin/uvicorn holdings_search.web.app:app --port 8765
```

Or with Docker: see `Dockerfile`, `compose.yaml` and `deploy/README.md`.

**API keys** (optional; each enables one source): the NLI Search API (`nli`) and Europeana (`europeana`). Give each
as an environment variable `HOLDINGS_<NAME>_KEY`, a file named by `HOLDINGS_<NAME>_KEY_FILE` (Docker secrets), or a
`.<name>-key` file in the project root. Key files are git-ignored; never commit them.

**Password protection** (optional): set `HOLDINGS_WEB_PASSWORD` (or `HOLDINGS_WEB_PASSWORD_FILE`) and
`HOLDINGS_WEB_USER`, and the whole site asks for HTTP Basic auth.

**Saved title lists:** run the matching `scripts/build_*.py`; each explains where its input comes from. The
HathiTrust index is refreshed monthly by `deploy/update_hathifiles.sh`.

**Please be gentle with the catalogs.** Every request is cached (`cache/http_cache.sqlite`) and spaced out per
source, searches are queued, and each visitor is limited to two lists at a time and 30 single-title searches an
hour. Keep it that way if you run your own copy: these are shared public services.

## Privacy

Searches and uploaded lists are stored with their results for 90 days, then deleted. Only titles (with place and
years) are sent to the sources, not who asked. No cookies, analytics or third-party resources; the heading font is
served locally.

## Credits

Built by Raphael Halff as part of the [JTS/AJL Certificate in Judaica and Hebraica
Librarianship](https://www.jtsa.edu/hidden-page/judaica-librarianship-certification/) program, during an
internship at Brandeis University Library with Rachel Greenblatt.

Heading font: [Frank Ruhl Libre](https://github.com/fontef/frankruhllibre), SIL Open Font License
(`holdings_search/web/static/fonts/OFL.txt`).

Contact: [raphi@yiddish.nu](mailto:raphi@yiddish.nu)

## License

[GNU Affero General Public License v3.0](LICENSE). If you run a modified version as a web service, you must offer
its users the source of your version.
