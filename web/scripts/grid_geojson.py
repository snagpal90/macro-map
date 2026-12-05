"""Writes high-voltage transmission lines and substations as GeoJSON lines for the map's grid overlay.

Sources (HIFLD data, frozen around 2022-2023 after HIFLD Open closed in 2025):
  lines        NASA NCCS mirror of HIFLD "Electric Power Transmission Lines" (voltage in kV)
  substations  ORNL/HIFLD "Substations" service (MAX_VOLT in kV)
Only 230 kV and up is kept: that's the backbone large loads (data centers, plants) connect to.
Exits 0 with no files if a service is unreachable, so the boundary tiles still build.
"""
import json
import sys
import time
from pathlib import Path

import requests

LINES = "https://maps.nccs.nasa.gov/mapping/rest/services/hifld_open/energy/FeatureServer/21/query"
SUBS = "https://services.arcgis.com/njFNhDsUCentVYJW/ArcGIS/rest/services/Substations/FeatureServer/0/query"
MIN_KV = 230
UA = {"User-Agent": "macro-map-tiles/0.1 (private research tool)"}


def pages(url: str, where: str, fields: str, page: int):
    off = 0
    while True:
        for attempt in range(4):
            try:
                r = requests.get(url, params={"where": where, "outFields": fields, "outSR": 4326, "f": "geojson",
                                              "resultOffset": off, "resultRecordCount": page,
                                              "orderByFields": "objectid" if "nasa" in url else "OBJECTID"},
                                 headers=UA, timeout=180)
                r.raise_for_status()
                feats = r.json().get("features", [])
                break
            except Exception as e:  # noqa: BLE001
                if attempt == 3:
                    raise
                print(f"retry {url} offset {off}: {e}")
                time.sleep(5 * (attempt + 1))
        yield from feats
        if len(feats) < page:
            return
        off += len(feats)


def kv_bucket(v):
    return 765 if v >= 700 else 500 if v >= 450 else 345 if v >= 300 else 230


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    try:
        with open(out / "lines.geojsonl", "w") as f:
            for ft in pages(LINES, f"voltage >= {MIN_KV}", "voltage,volt_class,owner,status", 2000):
                p = ft.get("properties") or {}
                v = p.get("voltage") or 0
                if not ft.get("geometry") or v < MIN_KV:
                    continue
                ft["properties"] = {"kv": kv_bucket(v), "volt": round(v), "owner": (p.get("owner") or "")[:60]}
                ft["tippecanoe"] = {"minzoom": 3 if v >= 450 else 4 if v >= 300 else 5}
                f.write(json.dumps(ft) + "\n")
                n += 1
        print(f"lines: {n}")
        m = 0
        with open(out / "subs.geojsonl", "w") as f:
            for ft in pages(SUBS, f"MAX_VOLT >= {MIN_KV} AND STATUS = 'IN SERVICE'", "NAME,MAX_VOLT,LINES,COUNTYFIPS", 2000):
                p = ft.get("properties") or {}
                v = p.get("MAX_VOLT") or 0
                if not ft.get("geometry"):
                    continue
                ft["properties"] = {"kv": kv_bucket(v), "volt": round(v), "name": (p.get("NAME") or "")[:60],
                                    "lines": p.get("LINES")}
                ft["tippecanoe"] = {"minzoom": 4 if v >= 450 else 5 if v >= 300 else 6}
                f.write(json.dumps(ft) + "\n")
                m += 1
        print(f"substations: {m}")
    except Exception as e:  # noqa: BLE001
        print(f"::warning::grid overlay skipped: {e}")
        for p in out.glob("*.geojsonl"):
            if p.name in ("lines.geojsonl", "subs.geojsonl"):
                p.unlink()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
