#!/usr/bin/env python3
"""
Build a library-catalog registry from two saved source lists:

  uploads/librarything-sources.html   LibraryThing "add books" all-sources page
  uploads/alma-external-sources.html  Ex Libris "List of Alma's External Resources"
  uploads/zbrary/*.html               Z-brary directory of Z39.50/SRU targets (z-brary.com)

Writes data/registry/sources.csv: one row per catalog, with whatever
connection details are known (Z39.50 host/port/database, SRU base URL, Alma
institution code), place, and provenance. This is the starting point for the
public tool's library picker; endpoint health is checked separately.

    venv/bin/python scripts/build_registry.py
"""

import csv
import re
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
LT_HTML = ROOT / "uploads" / "librarything-sources.html"
ALMA_HTML = ROOT / "uploads" / "alma-external-sources.html"
ZBRARY_DIR = ROOT / "uploads" / "zbrary"
OUT = ROOT / "data" / "registry" / "sources.csv"

FIELDS = ["name", "country", "place", "region", "source_list", "lt_id", "lt_status", "protocol",
          "host", "port", "database", "sru_url", "alma_inst", "access", "notes"]

ALMA_HOST_RE = re.compile(r"alma\.exlibrisgroup\.com", re.I)
ALMA_INST_RE = re.compile(r"^\d{2,3}[A-Z0-9_]+$")
CONN_RE = re.compile(r"Connection details:\s*\[?(?:https?://)?([^\s:\]/]+):(\d+)/([^\s\]\)?]*)")
# "University X (Waltham, MA)" -> place "Waltham", region "MA"
PLACE_RE = re.compile(r"\(([^()]*)\)\s*$")


def split_place(name):
    m = PLACE_RE.search(name)
    if not m:
        return "", ""
    parts = [p.strip() for p in m.group(1).split(",") if p.strip()]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return ", ".join(parts[:-1]), parts[-1]


def alma_inst(host, db):
    if host and ALMA_HOST_RE.search(host) and db and ALMA_INST_RE.match(db):
        return db.upper() if db.upper().endswith(("_INST", "_NETWORK")) or "_" in db else db
    return ""


def parse_librarything():
    soup = BeautifulSoup(LT_HTML.read_text("utf-8", errors="replace"), "html.parser")
    rows, seen = [], set()
    for block in soup.select("div.lt2_columnar"):
        h3 = block.find("h3")
        country = h3.get_text(strip=True) if h3 else ""
        if country == "Amazonia":
            continue
        for sc in block.select("div.source_container"):
            a = sc.find("a", attrs={"data-source-id": True})
            if not a:
                continue
            lt_id = a["data-source-id"]
            name = a.get_text(" ", strip=True)
            if name.lower().startswith("amazon") or (lt_id, country) in seen:
                continue
            seen.add((lt_id, country))
            broken = "not_working" in (sc.get("class") or [])
            info = sc.find(attrs={"data-not-working-info": True})
            info_text = info.get_text(" ", strip=True) if info else ""
            host = port = db = ""
            m = CONN_RE.search(info_text)
            if m:
                host, port, db = m.group(1), m.group(2), m.group(3)
            place, region = split_place(name)
            inst = alma_inst(host, db)
            rows.append({
                "name": name, "country": country, "place": place, "region": region,
                "source_list": "librarything", "lt_id": lt_id,
                "lt_status": "broken" if broken else "working",
                "protocol": "alma" if inst else ("z3950" if host else ""),
                "host": host, "port": port, "database": db, "alma_inst": inst,
                "notes": "" if m or not info_text else info_text[:200],
            })
    return rows


def parse_alma():
    soup = BeautifulSoup(ALMA_HTML.read_text("utf-8", errors="replace"), "html.parser")
    rows = []
    for tr in soup.find("table").find_all("tr")[1:]:
        c = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
        if len(c) < 8:
            continue
        name, typ, _id, access, base, host, port, db = c[:8]
        inst = alma_inst(host, db)
        rows.append({
            "name": name, "source_list": "alma_external",
            "protocol": "alma" if inst else ("sru" if typ.upper() == "SRU" else "z3950"),
            "host": host, "port": port, "database": db, "sru_url": base,
            "alma_inst": inst, "access": access.lower(),
        })
    return rows


def parse_zbrary():
    rows = []
    for page in sorted(ZBRARY_DIR.glob("*.html")):
        soup = BeautifulSoup(page.read_text("utf-8", errors="replace"), "html.parser")
        for tr in soup.find_all("tr")[1:]:
            c = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
            if len(c) < 5 or not c[0]:
                continue
            name, target, address, port, db = [re.sub(r"\s+", " ", x) for x in c[:5]]
            doc = c[5] if len(c) > 5 else ""
            note = c[6] if len(c) > 6 else ""
            is_sru = address.lower().startswith("http") or "sru" in target.lower()
            inst = alma_inst(address, db)
            place, region = split_place(name)
            rows.append({
                "name": name, "place": place, "region": region, "source_list": "zbrary",
                "protocol": "alma" if inst else ("sru" if is_sru else "z3950"),
                "host": "" if is_sru else address, "port": port, "database": db,
                "sru_url": address if is_sru else "", "alma_inst": inst,
                "notes": "; ".join(x for x in (target, doc, note) if x)[:300],
            })
    return rows


def main():
    lt, alma, zb = parse_librarything(), parse_alma(), parse_zbrary()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in lt + alma + zb:
            w.writerow({k: r.get(k, "") for k in FIELDS})
    with_conn = sum(1 for r in lt if r["host"])
    print(f"LibraryThing: {len(lt)} catalogs ({sum(r['lt_status']=='working' for r in lt)} working, "
          f"{with_conn} with connection details, {sum(bool(r['alma_inst']) for r in lt)} Alma codes)")
    print(f"Alma external: {len(alma)} catalogs ({sum(r['protocol']=='sru' for r in alma)} SRU, "
          f"{sum(r['access']=='free' for r in alma)} free, {sum(bool(r['alma_inst']) for r in alma)} Alma codes)")
    print(f"Z-brary: {len(zb)} targets ({sum(r['protocol']=='sru' for r in zb)} SRU, "
          f"{sum(bool(r['alma_inst']) for r in zb)} Alma codes)")
    print(f"Wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
