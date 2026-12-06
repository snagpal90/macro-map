"""Writes freight infrastructure as line-delimited GeoJSON for the map's Freight overlay (BTS National
Transportation Atlas Database, NTAD):
  rail      Class I railroad main lines (North American Rail Network, US segments owned by a Class I railroad)
  ramps     rail intermodal terminals (TOFC/COFC: trailers and containers on flatcars)
  ports     USACE principal ports, with total and foreign tonnage (port areas drawn as points at their center)
  airports  FAA Part 139 certificated airports (the ones that can serve scheduled airline flights)
Exits 0 with whatever it could fetch, so the other tiles still build.

  python web/scripts/freight_geojson.py OUT_DIR
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from grid_geojson import pages  # noqa: E402  (shared ArcGIS paging with retries)

NTAD = "https://services.arcgis.com/xOi1kZaI0eWDREZv/ArcGIS/rest/services/{}/FeatureServer/0/query"
RAIL = NTAD.format("NTAD_North_American_Rail_Network_Lines")
RAMPS = NTAD.format("NTAD_Intermodal_Freight_Facilities_Rail_TOFC_COFC")
AIRPORTS = NTAD.format("NTAD_Aviation_Facilities")
PORTS = "https://geo.dot.gov/server/rest/services/hosted/principal_ports_view/FeatureServer/0/query"
CLASS_I = ["BNSF", "UP", "CSXT", "NS", "CN", "CPRS", "KCS", "CPKC", "CP"]


def center(geom: dict):
    """Rough center of a GeoJSON polygon/multipolygon (mean of its outer ring points)."""
    rings = geom["coordinates"] if geom["type"] == "Polygon" else [p[0] for p in geom["coordinates"]]
    pts = [pt for ring in rings[:1] for pt in ring] if geom["type"] == "Polygon" else [pt for ring in rings for pt in ring]
    return [round(sum(p[0] for p in pts) / len(pts), 5), round(sum(p[1] for p in pts) / len(pts), 5)]


def point(lon, lat, props, minzoom):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lon, 5), round(lat, 5)]},
            "properties": props, "tippecanoe": {"minzoom": minzoom}}


def safe(name, fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        print(f"::warning::Freight {name}: {e}")
        return []


def rail():
    owners = ",".join(f"'{o}'" for o in CLASS_I)
    out = []
    for f in pages(RAIL, f"COUNTRY = 'US' AND RROWNER1 IN ({owners}) AND (YARDNAME IS NULL OR YARDNAME = '')",
                   "RROWNER1,TRACKS", 1000):
        if f.get("geometry"):
            a = f.get("properties") or {}
            out.append({"type": "Feature", "geometry": f["geometry"],
                        "properties": {"owner": a.get("RROWNER1"), "tracks": a.get("TRACKS")}, "tippecanoe": {"minzoom": 3}})
    return out


def ramps():
    out = []
    for f in pages(RAMPS, "1=1", "TERMINAL,CITY,STATE,RAIL_CO,LAT,LON", 2000):
        a = f.get("properties") or {}
        g = (f.get("geometry") or {}).get("coordinates") or [a.get("LON"), a.get("LAT")]
        if g and g[0] is not None:
            out.append(point(g[0], g[1], {"name": a.get("TERMINAL"), "city": f"{a.get('CITY')}, {a.get('STATE')}",
                                          "rail": a.get("RAIL_CO")}, 3))
    return out


def ports():
    out = []
    for f in pages(PORTS, "1=1", "portname,rank,total,foreign_,imports,exports", 1000):
        a, g = f.get("properties") or {}, f.get("geometry")
        if g:
            lon, lat = center(g)
            tons = a.get("total") or 0
            out.append(point(lon, lat, {"name": a.get("portname"), "rank": a.get("rank"), "tons": tons,
                                        "foreign": a.get("foreign_"), "imports": a.get("imports"), "exports": a.get("exports")},
                             3 if tons >= 20_000_000 else 5))
    return out


def airports():
    out = []
    for f in pages(AIRPORTS, "FAR_139_TYPE_CODE IS NOT NULL AND FAR_139_TYPE_CODE <> ''",
                   "ARPT_ID,ARPT_NAME,CITY,STATE_CODE,FAR_139_TYPE_CODE,LAT_DECIMAL,LONG_DECIMAL", 2000):
        a = f.get("properties") or {}
        lon, lat = a.get("LONG_DECIMAL"), a.get("LAT_DECIMAL")
        if lon is None:
            g = (f.get("geometry") or {}).get("coordinates")
            lon, lat = (g or [None, None])[:2]
        if lon is not None:
            out.append(point(lon, lat, {"name": a.get("ARPT_NAME"), "code": a.get("ARPT_ID"),
                                        "city": f"{a.get('CITY')}, {a.get('STATE_CODE')}", "part139": a.get("FAR_139_TYPE_CODE")}, 4))
    return out


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, fn in (("rail", rail), ("ramps", ramps), ("ports", ports), ("airports", airports)):
        feats = safe(name, fn)
        if feats:
            with open(out / f"{name}.geojsonl", "w") as f:
                for ft in feats:
                    f.write(json.dumps(ft) + "\n")
        print(f"freight {name}: {len(feats)} features")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
