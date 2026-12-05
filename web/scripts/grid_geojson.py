"""Writes high-voltage transmission lines and substations as GeoJSON lines for the map's grid overlay.

Sources (HIFLD data, frozen after HIFLD Open closed in 2025):
  lines        HIFLD "Electric Power Transmission Lines" national file (Dec 2021) on GeoPlatform ArcGIS Online,
               with the NASA NCCS mirror as a backup
  substations  where 230 kV+ lines end (merged within ~500 m), plus ORNL's (incomplete) substation layer
Only 230 kV and up is kept: that's the backbone large loads (data centers, plants) connect to.
Exits 0 with no files if no line source is reachable, so the boundary tiles still build.
"""
import json
import sys
import time
from pathlib import Path

import requests

LINE_SOURCES = [
    "https://services2.arcgis.com/wdQEqhSQSuYA89VW/ArcGIS/rest/services/ElectricTransLines12012021/FeatureServer/0/query",
    "https://maps.nccs.nasa.gov/mapping/rest/services/hifld_open/energy/FeatureServer/21/query",
]
SUBS = "https://services.arcgis.com/njFNhDsUCentVYJW/ArcGIS/rest/services/Substations/FeatureServer/0/query"
MIN_KV = 230
UA = {"User-Agent": "macro-map-tiles/0.1 (private research tool)"}


def pages(url: str, where: str, fields: str, page: int):
    off = 0
    while True:
        for attempt in range(4):
            try:
                r = requests.get(url, params={"where": where, "outFields": fields, "outSR": 4326, "f": "geojson",
                                              "resultOffset": off, "resultRecordCount": page},
                                 headers=UA, timeout=180)
                r.raise_for_status()
                js = r.json()
                if "error" in js:
                    raise RuntimeError(js["error"])
                feats = js.get("features", [])
                break
            except Exception as e:  # noqa: BLE001
                if attempt == 3:
                    raise
                print(f"retry {url} offset {off}: {e}")
                time.sleep(5 * (attempt + 1))
        yield from feats
        if len(feats) < page and not js.get("exceededTransferLimit") and not (js.get("properties") or {}).get("exceededTransferLimit"):
            return
        if not feats:
            return
        off += len(feats)


def kv_bucket(v):
    return 765 if v >= 700 else 500 if v >= 450 else 345 if v >= 300 else 230


def sub_feature(kv, lon, lat, name, lines):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lon, 5), round(lat, 5)]},
            "properties": {"kv": kv_bucket(kv), "volt": round(kv), "name": name, "lines": lines},
            "tippecanoe": {"minzoom": 4 if kv >= 450 else 5 if kv >= 300 else 6}}


def write_lines(out: Path) -> dict:
    """Lines file from the first source that answers; returns line-end points key -> [kv, lon, lat, count]."""
    for url in LINE_SOURCES:
        ends: dict = {}
        n = 0
        try:
            with open(out / "lines.geojsonl", "w") as f:
                for ft in pages(url, f"VOLTAGE >= {MIN_KV}", "VOLTAGE,OWNER", 1000):
                    p = {k.lower(): v for k, v in (ft.get("properties") or {}).items()}
                    v = p.get("voltage") or 0
                    g = ft.get("geometry")
                    if not g or v < MIN_KV or v > 2000:
                        continue
                    ft["properties"] = {"kv": kv_bucket(v), "volt": round(v), "owner": (p.get("owner") or "")[:60]}
                    ft["tippecanoe"] = {"minzoom": 3 if v >= 450 else 4 if v >= 300 else 5}
                    f.write(json.dumps(ft) + "\n")
                    n += 1
                    paths = g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]]
                    if paths and paths[0]:
                        for x, y in (paths[0][0][:2], paths[-1][-1][:2]):
                            k = (round(x / 0.005), round(y / 0.005))
                            e = ends.setdefault(k, [0, x, y, 0])
                            e[0] = max(e[0], v)
                            e[3] += 1
            if n > 1000:
                print(f"lines: {n} from {url}")
                return ends
            print(f"::warning::only {n} lines from {url}")
        except Exception as e:  # noqa: BLE001
            print(f"::warning::lines from {url} failed: {e}")
    (out / "lines.geojsonl").unlink(missing_ok=True)
    return {}


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    ends = write_lines(out)
    if not ends:
        print("::warning::grid overlay skipped: no transmission line source reachable")
        return
    m = 0
    seen = set()
    with open(out / "subs.geojsonl", "w") as f:
        try:
            for ft in pages(SUBS, f"MAX_VOLT >= {MIN_KV}", "NAME,MAX_VOLT,LINES,STATUS", 2000):
                p = ft.get("properties") or {}
                g = ft.get("geometry")
                if not g or "SERVICE" not in str(p.get("STATUS", "IN SERVICE")).upper():
                    continue
                x, y = g["coordinates"][:2]
                seen.add((round(x / 0.005), round(y / 0.005)))
                f.write(json.dumps(sub_feature(p.get("MAX_VOLT") or MIN_KV, x, y, (p.get("NAME") or "")[:60], p.get("LINES"))) + "\n")
                m += 1
        except Exception as e:  # noqa: BLE001
            print(f"::warning::ORNL substations skipped: {e}")
        for k, (kv, x, y, cnt) in ends.items():
            if k in seen:
                continue
            f.write(json.dumps(sub_feature(kv, x, y, "Substation or junction", cnt)) + "\n")
            m += 1
    print(f"substations: {m}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
