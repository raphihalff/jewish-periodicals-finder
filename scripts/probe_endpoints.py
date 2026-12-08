#!/usr/bin/env python3
"""
Check which catalogs in data/registry/sources.csv actually answer.

  alma   For each Alma institution code, find the pod host whose public SRU
         endpoint accepts it (institution-specific hostnames return an empty
         page; only the right naXX/euXX/apXX pod answers).
  z3950  Connect + run a test search via YAZ's zoomsh.

Results go to data/registry/endpoints.csv, keyed by registry row, and are
merged on re-runs so slow probes can be done in batches.

    venv/bin/python scripts/probe_endpoints.py alma
    venv/bin/python scripts/probe_endpoints.py z3950 --country USA --country Israel
"""

import argparse
import csv
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "data" / "registry" / "sources.csv"
OUT = ROOT / "data" / "registry" / "endpoints.csv"
FIELDS = ["key", "name", "country", "protocol", "endpoint", "status", "detail", "checked"]

NA = ["na01", "na02", "na03", "na04", "na05", "na06", "na07", "na08", "na91"]
EU = ["eu00", "eu01", "eu02", "eu03", "eu04", "eu05", "eu06"]
AP = ["ap01", "ap02", "cn01"]
TEST_QUERY = 'alma.title="history"'

session = requests.Session()
session.headers["User-Agent"] = "jewish-periodicals-finder/1.0 (+https://tsaytshriftn.yiddish.nu; endpoint check)"


def pod_order(code, host):
    m = re.match(r"(na|eu|ap|cn)\d{2}", host or "")
    first = [m.group(0)] if m else []
    if code[:2] in ("01",) or code.startswith("1"):
        order = NA + EU + AP
    elif code[:2] in ("61", "64", "65", "81", "82", "85", "86", "88"):
        order = AP + EU + NA
    else:
        order = EU + NA + AP
    return first + [p for p in order if p not in first]


def probe_alma(row):
    code, host = row["alma_inst"], row["host"]
    for pod in pod_order(code, host):
        url = f"https://{pod}.alma.exlibrisgroup.com/view/sru/{code}"
        try:
            t = session.get(url, params={"version": "1.2", "operation": "searchRetrieve",
                                         "maximumRecords": "1", "query": TEST_QUERY}, timeout=15).text
        except requests.RequestException:
            continue
        m = re.search(r"numberOfRecords>(\d+)", t)
        if m:
            return url, "ok", f"{m.group(1)} records for test query"
        if "Invalid institution code" not in t and "diagnostic" in t:
            return url, "error", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t))[:150]
    return "", "no_public_sru", "no pod accepted this institution code"


def probe_z3950(row):
    target = f"{row['host']}:{row['port']}/{row['database']}"
    try:
        p = subprocess.run(["zoomsh", "set timeout 15", f"connect {target}",
                            "search @attr 1=4 history", "quit"],
                           capture_output=True, text=True, timeout=40)
        out = p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        return target, "timeout", ""
    m = re.search(r": (\d+) hits", out)
    if m:
        return target, "ok", f"{m.group(1)} hits for test query"
    err = re.search(r"error: ([^\n]+)", out)
    return target, "error", (err.group(1) if err else out.strip())[:150]


def load_existing():
    if not OUT.exists():
        return {}
    with OUT.open(encoding="utf-8") as f:
        return {r["key"]: r for r in csv.DictReader(f)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("protocol", choices=["alma", "z3950"])
    ap.add_argument("--country", action="append", help="only rows from these countries (repeatable)")
    ap.add_argument("--workers", type=int, default=12)
    args = ap.parse_args()

    with REGISTRY.open(encoding="utf-8") as f:
        rows = [dict(r, key=f"{r['source_list']}:{r['lt_id'] or r['name']}") for r in csv.DictReader(f)]
    if args.protocol == "alma":
        todo = [r for r in rows if r["alma_inst"]]
        fn = probe_alma
    else:
        if not shutil.which("zoomsh"):
            raise SystemExit("zoomsh not found -- install YAZ (brew install yaz)")
        todo = [r for r in rows if r["protocol"] == "z3950" and r["host"] and r["port"]]
        fn = probe_z3950
    if args.country:
        todo = [r for r in todo if r["country"] in args.country or (not r["country"] and "" in args.country)]
    # Same endpoint listed twice (LibraryThing + Alma list) -> probe once.
    uniq = {}
    for r in todo:
        uniq.setdefault((r["alma_inst"] or f"{r['host']}:{r['port']}/{r['database']}").lower(), r)
    print(f"Probing {len(uniq)} {args.protocol} endpoints ({len(todo)} registry rows)...")

    results = load_existing()
    stamp = time.strftime("%Y-%m-%d")
    with ThreadPoolExecutor(args.workers) as pool:
        probed = dict(zip(uniq, pool.map(fn, uniq.values())))
    for r in todo:
        endpoint, status, detail = probed[(r["alma_inst"] or f"{r['host']}:{r['port']}/{r['database']}").lower()]
        results[r["key"]] = {"key": r["key"], "name": r["name"], "country": r["country"],
                             "protocol": args.protocol, "endpoint": endpoint, "status": status,
                             "detail": detail, "checked": stamp}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(results.values())
    counts = {}
    for v in probed.values():
        counts[v[1]] = counts.get(v[1], 0) + 1
    print("Results:", counts)
    print(f"Wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
