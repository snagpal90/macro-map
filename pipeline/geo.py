"""Loads Census cartographic boundary files into core.geography.

States, metros (CBSAs) and counties get simplified polygons in the database (small, useful for spatial
queries). Tracts get a centroid only: their full shapes are large and go to the map as vector tiles
(phase 2), which keeps the database inside the free tier.

  python -m pipeline geo                    # newest available year, all levels
  python -m pipeline geo --year 2024 --levels state,county
"""
from __future__ import annotations

import io
import tempfile
import zipfile
from datetime import date
from pathlib import Path

import geopandas as gpd
import requests

from . import storage
from .loaders.base import USER_AGENT

BASE = "https://www2.census.gov/geo/tiger/GENZ{y}/shp/"
NATIONAL = {"state": "cb_{y}_us_state_500k.zip", "county": "cb_{y}_us_county_500k.zip",
            "cbsa": "cb_{y}_us_cbsa_500k.zip"}
TRACT = "cb_{y}_{st}_tract_500k.zip"
# 50 states + DC + Puerto Rico
STATE_FIPS = ["01", "02", "04", "05", "06", "08", "09", "10", "11", "12", "13", "15", "16", "17", "18", "19", "20",
              "21", "22", "23", "24", "25", "26", "27", "28", "29", "30", "31", "32", "33", "34", "35", "36", "37",
              "38", "39", "40", "41", "42", "44", "45", "46", "47", "48", "49", "50", "51", "53", "54", "55", "56", "72"]
SIMPLIFY_DEG = {"state": 0.005, "cbsa": 0.002, "county": 0.001}


def _download(http: requests.Session, url: str) -> bytes | None:
    r = http.get(url, timeout=300)
    return r.content if r.status_code == 200 else None


def newest_year(http: requests.Session) -> int:
    for y in range(date.today().year, date.today().year - 4, -1):
        r = http.head(BASE.format(y=y) + NATIONAL["state"].format(y=y), timeout=60, allow_redirects=True)
        kind = r.headers.get("Content-Type", "")
        size = int(r.headers.get("Content-Length") or 0)
        # Census can answer 200 with an HTML page for a year that isn't posted yet; only a real zip counts
        if r.status_code == 200 and "html" not in kind and size > 100_000:
            return y
    raise RuntimeError("No recent cartographic boundary files found")


def read_zip(data: bytes) -> gpd.GeoDataFrame:
    with tempfile.TemporaryDirectory() as tmp:
        zipfile.ZipFile(io.BytesIO(data)).extractall(tmp)
        shp = next(Path(tmp).glob("*.shp"))
        return gpd.read_file(shp).to_crs(4326)


def to_rows(level: str, gdf: gpd.GeoDataFrame, year: int) -> gpd.GeoDataFrame:
    g = gdf.drop(columns=gdf.geometry.name)
    g.columns = [c.upper() for c in g.columns]
    out = gpd.GeoDataFrame(geometry=gdf.geometry.values, crs=4326)
    out["code"] = g["GEOID"].astype(str)
    if level == "state":
        out["name"] = g["NAME"]
        out["state_fips"] = g["STATEFP"]
    elif level == "county":
        state = g["STATE_NAME"] if "STATE_NAME" in g else g.get("STUSPS", "")
        out["name"] = g["NAMELSAD"] + ", " + state if "NAMELSAD" in g else g["NAME"]
        out["state_fips"] = g["STATEFP"]
    elif level == "cbsa":
        out["name"] = g["NAME"]
        out["state_fips"] = None
    elif level == "tract":
        parts = [g["NAMELSAD"] if "NAMELSAD" in g else "Tract " + g["NAME"]]
        if "NAMELSADCO" in g:
            parts.append(g["NAMELSADCO"])
        if "STUSPS" in g:
            parts.append(g["STUSPS"])
        name = parts[0]
        for p in parts[1:]:
            name = name + ", " + p
        out["name"] = name
        out["state_fips"] = g["STATEFP"]
    if level == "cbsa" and "LSAD" in g:
        out = out[g["LSAD"].isin(["M1", "M2"]).values]   # metro + micro areas only
    out["level"] = level
    out["geo_id"] = level + ":" + out["code"]
    out["boundary_vintage"] = year
    return out


def upsert(conn, level: str, rows: gpd.GeoDataFrame) -> int:
    keep_shape = level != "tract"
    tol = SIMPLIFY_DEG.get(level, 0)
    # centroid of the true shape, computed in an equal-area projection
    cent = rows.geometry.to_crs(5070).centroid.to_crs(4326)
    data = []
    for r, c in zip(rows.itertuples(index=False), cent):
        geom = r.geometry.simplify(tol, preserve_topology=True).wkb_hex if keep_shape else None
        data.append((r.geo_id, r.level, r.code, r.name, r.state_fips, r.boundary_vintage, geom, c.wkb_hex))
    with conn.cursor() as cur:
        cur.executemany(
            """insert into core.geography (geo_id, level, code, name, state_fips, boundary_vintage, geom, centroid)
               values (%s, %s, %s, %s, %s, %s,
                       case when %s::text is null then null else ST_Multi(ST_GeomFromWKB(decode(%s, 'hex'), 4326)) end,
                       ST_GeomFromWKB(decode(%s, 'hex'), 4326))
               on conflict (geo_id) do update set name = excluded.name, state_fips = excluded.state_fips,
                 boundary_vintage = excluded.boundary_vintage, geom = excluded.geom, centroid = excluded.centroid""",
            [(a, b, c, d, e, f, g, g, h) for a, b, c, d, e, f, g, h in data],
        )
    conn.commit()
    return len(data)


def load(conn, year: int | None, levels: list[str], archive: storage.Archive) -> dict:
    http = requests.Session()
    http.headers["User-Agent"] = USER_AGENT
    year = year or newest_year(http)
    done: dict[str, int] = {}
    for level in levels:
        files = ([NATIONAL[level].format(y=year)] if level != "tract"
                 else [TRACT.format(y=year, st=s) for s in STATE_FIPS])
        total = 0
        for fname in files:
            data = _download(http, BASE.format(y=year) + fname)
            if data is None:
                raise RuntimeError(f"missing boundary file {fname}")
            archive.put(f"raw/census_geo/{year}/{fname}", data)
            rows = to_rows(level, read_zip(data), year)
            total += upsert(conn, level, rows)
        done[level] = total
    return {"year": year, "loaded": done}
