"""Writes Census boundary files as line-delimited GeoJSON for tippecanoe (map tiles).

Each feature keeps two properties, GEOID (matches core.geography.code) and NAME, plus a tippecanoe minzoom so the
finer layers only appear in tiles where the app can show them.

  python web/scripts/boundaries_geojson.py OUT_DIR [--year 2025]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import requests  # noqa: E402

from pipeline import geo  # noqa: E402
from pipeline.loaders.base import USER_AGENT  # noqa: E402

MINZOOM = {"state": 0, "cbsa": 2, "county": 3, "tract": 8}   # tracts only from metro-and-closer zoom


def get_zip(http: requests.Session, url: str, tries: int = 5) -> bytes | None:
    """Census sometimes answers with an HTML page instead of the zip when hit quickly; wait and retry."""
    for i in range(tries):
        try:
            data = geo._download(http, url)
        except requests.RequestException:
            data = None
        if data and data[:2] == b"PK":
            return data
        time.sleep(3 * (i + 1))
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--year", type=int)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    http = requests.Session()
    http.headers["User-Agent"] = USER_AGENT
    year = a.year or geo.newest_year(http)
    if not a.year and get_zip(http, geo.BASE.format(y=year) + geo.NATIONAL["state"].format(y=year), tries=2) is None:
        print(f"::warning::{year} boundary files aren't downloadable yet; using {year - 1}")
        year -= 1
    files = {level: [fname.format(y=year)] for level, fname in geo.NATIONAL.items()}
    files["tract"] = [geo.TRACT.format(y=year, st=st) for st in geo.STATE_FIPS]   # one file per state
    for level, names in files.items():
        n = 0
        with open(out / f"{level}.geojsonl", "w") as f:
            for fname in names:
                url = geo.BASE.format(y=year) + fname
                data = get_zip(http, url)
                if data is None:
                    if level == "tract":   # a missing state's tracts shouldn't block the whole map
                        print(f"::warning::Could not download {url}; those tracts won't draw")
                        continue
                    raise SystemExit(f"Could not download {url}")
                rows = geo.to_rows(level, geo.read_zip(data), year)
                for code, name, g in zip(rows["code"], rows["name"], rows.geometry):
                    f.write(json.dumps({"type": "Feature", "properties": {"GEOID": code, "NAME": name},
                                        "tippecanoe": {"minzoom": MINZOOM[level]},
                                        "geometry": g.__geo_interface__}) + "\n")
                    n += 1
        print(f"{level}: {n} shapes ({year})")
    (out / "YEAR").write_text(str(year))


if __name__ == "__main__":
    main()
