# Connector candidates

Sources the Finder could search but doesn't yet. Status as of 22 Nov 2026. Check a
site's terms and robots.txt before building, and never work around bot protection.

## Digital collections

| Source | Why | Access route | Status |
|---|---|---|---|
| **Library of Congress newspapers** (Chronicling America and the loc.gov newspaper collection) | Many Yiddish issues: *Yidishes tageblat*, *Tog*, *Morgn-zhurnal*, *Tog-morgn-zhurnal*… (E. Niborski) | loc.gov JSON API (public, behind a Cloudflare check that lets the server through) | **Built** as a saved title list (7 newspapers; rebuild with scripts/build_loc_newspapers.py). The wider loc.gov newspaper collection, beyond Chronicling America, still to add |
| **Gallica (BnF)** | Paris Yiddish press: *Der emes*, *Parizer moment*, *Solidaritet*, *Yidishe vokh*, *Parizer zhurnal*, *Pariz*, *Parizer shriftn*, *Der veker* (E. Niborski; 9 titles now in his list) | Gallica SRU API (public) | To build; partly reached via Europeana |
| **Royal Danish Library** | Copenhagen Yiddish press (7 titles in Niborski's list) | Its Primo/Alma catalog (45KBDK); look for SRU | To check |
| **SOAS Digital Collections** | London Yiddish (*Loshn un lebn*, *Peysekh zhurnal*, *Di tsayt*) | SobekCM site; look for an API/OAI-PMH | To check |
| **University of Florida Digital Collections** | Paris, Buenos Aires, Havana Yiddish (jubilee issues, *IKUF*, *Havaner lebn*) | Found through UF's own catalog (records note the UFDC scan) | **Built** inside the Florida catalog connector: its scans show as open online. Only what UF has cataloged with a scan note |
| **Yad Vashem collections** | Lodz ghetto press and others | collections.yadvashem.org search; look for an API | To check |
| **Mémorial de la Shoah** | *Notre volonté / Unzer viln*, *Bulletin* | Static pages per title | Probably not worth a connector |
| **HebrewBooks** | Large Hebrew/Yiddish periodicals section | No public API, no answer to our request; periodicals list read through a parse.bot scraper | **Built** (Nov. 2026) as a saved, dated list (7,383 issues); refresh with `python -m holdings_search.connectors.hebrewbooks_parsebot` (10 parse.bot credits) |
| **Index to Yiddish Periodicals — article records** | Article-level index | In NLI's catalog, which blocks automated access | Ask NLI for an export or API |
| **epaveldas, Jagiellonian Library** | Lithuanian and Polish Yiddish press | No public API; reached through Europeana | Covered via Europeana |
| **Central Jewish Library (Warsaw)** | Polish-Jewish and Yiddish press | Offline (moving to a new repository) | Wait; links marked offline |
| **Libraria (Ukraine)** | Ukrainian periodicals | Proprietary, behind Cloudflare | Skip; index links only |

## Libraries

| Library | Why | Access route | Status |
|---|---|---|---|
| **Harvard** (holdings) | Records found, but no holdings shown | Alma Bibs API, read-only | Key requested via LTS |
| **Hebrew Union College** (Klau, incl. the American Jewish Periodical Center) | Major Judaica and American Jewish periodicals | Catalog is WorldCat Discovery only | Needs a WorldCat Search API key from an OCLC member |
| **Hebrew College** (Gann Library, Newton) | Near Brandeis | Z39.50 `hc-hl.mimas.opalsinfo.net:210/hc_hc` (web catalog disallows robots) | Works; paused before measuring |
| **Yeshiva University** | Major Judaica collection | EBSCO Locate; no Z39.50 database found | Ask YU about Z39.50/SRU |
| **Rutgers, Johns Hopkins, University of Florida, University of Michigan** | Regional research libraries with Judaica | Public Alma SRU | **Built** (Nov. 2026). Gainesville and Ann Arbor are outside the usual radius: they are searched when picked on the map, and Florida is also searched for its scans whenever digital sources are on |
| **Library of Congress** (print holdings) | National collection | Z39.50 (already a connector) | Built earlier |
| **Indiana University** (Bloomington) | Strong Jewish Studies and Yiddish collections | IUCAT (Blacklight) has a traffic check and robots.txt disallows search pages; its listed Z39.50 port (2200, database UNICORN) did not answer | Not built; ask IU Libraries for Z39.50/SRU access |
| **University of Chicago** | Large Judaica collection | VuFind catalog behind bot protection (Anubis, Cloudflare Turnstile); robots.txt disallows search pages | Not built; ask the library for Z39.50/SRU or an Alma SRU address |
| **Ohio State University** (Columbus) | Major Hebraica/Judaica collection; home of the OSU Union List (J. Galron) | Z39.50 works: `ohiolink-osu.alma.exlibrisgroup.com:1921/01OHIOLINK_OSU` (8 hits for "tsukunft"); no public SRU found; plain MARC records carry no holdings fields: try the OPAC record syntax, as for Columbia | To build; outside the usual radius, so searched when picked |
| **OSU Union List** (the list itself) | Where Jewish periodicals are digitized | The site now asks for a CAPTCHA: built from browser-saved pages (scripts/build_union_list.py), dated | Built; refresh by saving both tabs again |
| **Temple, Dartmouth, Maryland** | Regional research libraries with Judaica | Public Alma SRU answers | Measure on a Brandeis sample first |
| **Israel Union List (ULI)** | All Israeli academic libraries at once | Public Alma SRU on the network (eu01/972NNL_ULI_C); field 991 lists holders and their holdings | **Built** (Nov. 2026), searched with "Israeli libraries" |
| **WorldCat** | Holdings comparison | WorldCat Search API (member WSKey) | Needs a key |
