"""Domestic freight flows between FAF regions as curved arcs for the map (BTS/ORNL Freight Analysis Framework 5).

Reads the FAF5 regional database (2018 to latest year), keeps the newest year, drops pipeline moves and moves
within one region, sums each origin-destination pair over commodities and modes, and writes the largest pairs by
value as arcs (line-delimited GeoJSON for tippecanoe). Imports and exports are included on their domestic leg
(port of entry to destination, origin to port of exit).

  python web/scripts/faf_flows.py OUT_DIR
"""
from __future__ import annotations

import io
import json
import math
import re
import sys
import zipfile
from pathlib import Path

import pandas as pd
import requests

FAF_ZIP = "https://faf.ornl.gov/faf5/data/download_files/FAF5.7.1_2018-2024.zip"
ZONES = ("https://services.arcgis.com/xOi1kZaI0eWDREZv/arcgis/rest/services/NTAD_Freight_Analysis_Framework_Regions/"
         "FeatureServer/0/query")
UA = {"User-Agent": "macro-map-pipeline/0.1 (private research tool)"}
TOP_PAIRS = 1500
MODES = {1: "truck", 2: "rail", 3: "water", 4: "air", 5: "multiple modes", 6: "pipeline", 7: "other"}
# SCTG2 commodity groups, shortened
SCTG = {1: "Live animals/fish", 2: "Cereal grains", 3: "Agricultural products", 4: "Animal feed", 5: "Meat/seafood",
        6: "Milled grain products", 7: "Other foodstuffs", 8: "Alcoholic beverages", 9: "Tobacco products",
        10: "Building stone", 11: "Natural sands", 12: "Gravel", 13: "Nonmetallic minerals", 14: "Metallic ores",
        15: "Coal", 16: "Crude petroleum", 17: "Gasoline", 18: "Fuel oils", 19: "Natural gas and other fossil products",
        20: "Basic chemicals", 21: "Pharmaceuticals", 22: "Fertilizers", 23: "Chemical products", 24: "Plastics/rubber",
        25: "Logs", 26: "Wood products", 27: "Newsprint/paper", 28: "Paper articles", 29: "Printed products",
        30: "Textiles/leather", 31: "Nonmetal mineral products", 32: "Base metals", 33: "Articles of base metal",
        34: "Machinery", 35: "Electronics", 36: "Motorized vehicles", 37: "Transport equipment",
        38: "Precision instruments", 39: "Furniture", 40: "Miscellaneous manufactured products", 41: "Waste/scrap",
        43: "Mixed freight", 99: "Unknown"}


def zones() -> dict[int, dict]:
    r = requests.get(ZONES, params={"where": "1=1", "outFields": "FAF_Zone,FAF_Zone_D,INTPTLAT,INTPTLON,ALAND",
                                    "returnGeometry": "false", "f": "json", "resultRecordCount": 2000},
                     headers=UA, timeout=180)
    r.raise_for_status()
    out: dict[int, dict] = {}
    for f in r.json().get("features", []):
        a = f["attributes"]
        try:
            z = int(str(a["FAF_Zone"]).strip())
            lat, lon = float(a["INTPTLAT"]), float(a["INTPTLON"])
        except (TypeError, ValueError, KeyError):
            continue
        land = a.get("ALAND") or 0
        if z not in out or land > out[z]["land"]:   # zones split into several areas: use the biggest one's point
            out[z] = {"name": tidy(a.get("FAF_Zone_D") or str(z)), "lon": lon, "lat": lat, "land": land}
    return out


def tidy(name: str) -> str:
    """'Chicago-Naperville, IL-IN-WI CFS Area (IL Part)' -> 'Chicago-Naperville, IL (IL part)'; 'Rest of TX' stays."""
    s = re.sub(r"\s*CFS Area", "", str(name)).strip()
    return re.sub(r"\((\w\w) Part\)", r"(\1 part)", s)


def arc(a: tuple[float, float], b: tuple[float, float], n: int = 24) -> list[list[float]]:
    """A gentle curve from a to b (bulging to the right of travel), so A->B and B->A don't overlap."""
    (x1, y1), (x2, y2) = a, b
    dx, dy = x2 - x1, y2 - y1
    d = math.hypot(dx, dy) or 1
    k = 0.18 * d
    cx, cy = (x1 + x2) / 2 + k * dy / d, (y1 + y2) / 2 - k * dx / d
    pts = []
    for i in range(n + 1):
        t = i / n
        x = (1 - t) ** 2 * x1 + 2 * (1 - t) * t * cx + t ** 2 * x2
        y = (1 - t) ** 2 * y1 + 2 * (1 - t) * t * cy + t ** 2 * y2
        pts.append([round(x, 4), round(y, 4)])
    return pts


def read_faf(data: bytes) -> tuple[pd.DataFrame, int]:
    zf = zipfile.ZipFile(io.BytesIO(data))
    name = next(n for n in zf.namelist() if n.lower().endswith(".csv") and "faf5" in n.lower().split("/")[-1])
    head = pd.read_csv(zf.open(name), nrows=0).columns
    years = sorted(int(m.group(1)) for c in head if (m := re.fullmatch(r"tons_(\d{4})", c)))
    year = years[-1]
    cols = ["dms_orig", "dms_dest", "dms_mode", "sctg2", f"tons_{year}", f"value_{year}"]
    df = pd.read_csv(zf.open(name), usecols=cols)
    return df.rename(columns={f"tons_{year}": "tons", f"value_{year}": "value"}), year


def flows(df: pd.DataFrame, zs: dict[int, dict], year: int, top: int = TOP_PAIRS) -> list[dict]:
    df = df[(df["dms_mode"] != 6) & (df["dms_orig"] != df["dms_dest"])]
    df = df[df["dms_orig"].isin(zs) & df["dms_dest"].isin(zs)]
    pair = df.groupby(["dms_orig", "dms_dest"])[["tons", "value"]].sum()
    pair = pair[pair["value"] > 0].sort_values("value", ascending=False).head(top)
    keep = df.set_index(["dms_orig", "dms_dest"]).loc[pair.index].reset_index()
    by_mode = keep.groupby(["dms_orig", "dms_dest", "dms_mode"])["value"].sum()
    by_good = keep.groupby(["dms_orig", "dms_dest", "sctg2"])["value"].sum()
    out = []
    vmax = float(pair["value"].iloc[0]) if len(pair) else 1
    for (o, d), r in pair.iterrows():
        modes = by_mode.loc[(o, d)].sort_values(ascending=False)
        goods = by_good.loc[(o, d)].sort_values(ascending=False)
        a, b = zs[o], zs[d]
        out.append({"type": "Feature",
                    "geometry": {"type": "LineString", "coordinates": arc((a["lon"], a["lat"]), (b["lon"], b["lat"]))},
                    "properties": {"from": a["name"], "to": b["name"], "year": year,
                                   "tons_k": round(float(r["tons"]), 1),        # thousand tons
                                   "value_m": round(float(r["value"]), 1),      # million dollars
                                   "w": round(float(r["value"]) / vmax, 4),
                                   "mode": MODES.get(int(modes.index[0]), "other"),
                                   "mode_share": round(float(modes.iloc[0] / modes.sum()), 2),
                                   "goods": ", ".join(SCTG.get(int(g), str(g)) for g in goods.index[:3])},
                    "tippecanoe": {"minzoom": 0 if r["value"] >= pair["value"].quantile(0.8) else 3}})
    return out


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    try:
        zs = zones()
        r = requests.get(FAF_ZIP, headers=UA, timeout=900)
        r.raise_for_status()
        df, year = read_faf(r.content)
        feats = flows(df, zs, year)
    except Exception as e:  # noqa: BLE001
        print(f"::warning::FAF flows: {e}")
        return
    with open(out / "flows.geojsonl", "w") as f:
        for ft in feats:
            f.write(json.dumps(ft) + "\n")
    print(f"freight flows: {len(feats)} arcs ({year}, {len(zs)} regions)")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
