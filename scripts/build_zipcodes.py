"""Build holdings_search/web/zipcodes.csv (zip,lat,lon) for the web tool's
"US ZIP code" centre, from the Census Bureau's ZCTA gazetteer file.

  Download: https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2020_Gazetteer/2020_Gaz_zcta_national.zip
  venv/bin/python scripts/build_zipcodes.py path/to/2020_Gaz_zcta_national.txt

ZCTAs (ZIP Code Tabulation Areas) approximate ZIP codes; the internal point
of each is close enough for "within N miles". Public-domain data.
"""

import csv
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "holdings_search" / "web" / "zipcodes.csv"


def main(src):
    rows = []
    with open(src, encoding="utf-8") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            r = {k.strip(): (v or "").strip() for k, v in r.items()}
            rows.append((r["GEOID"], f"{float(r['INTPTLAT']):.4f}", f"{float(r['INTPTLONG']):.4f}"))
    with open(OUT, "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["zip", "lat", "lon"])
        w.writerows(sorted(rows))
    print(f"{len(rows)} ZIP codes -> {OUT}")


if __name__ == "__main__":
    main(sys.argv[1])
