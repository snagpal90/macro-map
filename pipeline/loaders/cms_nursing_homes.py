"""Nursing home beds and residents by county, from CMS Care Compare's nursing home provider file (free, no key).

CMS refreshes the file monthly; each run stores the current month, so history builds up from the first load.
Homes are placed in counties by their latitude/longitude.

  nh_beds        Medicare/Medicaid-certified nursing home beds
  nh_residents   average residents per day
  nh_occupancy_pct (Overlay Calc, in derive.py) = residents / beds
"""
from __future__ import annotations

import json
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

API = "https://data.cms.gov/provider-data/api/1/datastore/query/4pq5-n9py/0"
PAGE = 1500


def pick(row_keys: list[str], *names: str) -> str | None:
    """Find a column whatever its exact spelling ('Number of Certified Beds' / 'number_of_certified_beds')."""
    norm = {re.sub(r"[^a-z]", "", k.lower()): k for k in row_keys}
    for n in names:
        k = norm.get(re.sub(r"[^a-z]", "", n.lower()))
        if k:
            return k
    return None


class CmsNursingHomesLoader(Loader):
    source_id = "cms_nursing_homes"

    def fetch(self) -> list[RawFile]:
        rows, off = [], 0
        while True:
            js = self.get(API, limit=PAGE, offset=off, count="true", schema="false", keys="true").json()
            batch = js.get("results") or []
            rows.extend(batch)
            off += len(batch)
            if not batch or off >= int(js.get("count") or 0):
                break
        if len(rows) < 10000:
            raise RuntimeError(f"only {len(rows)} nursing homes returned; expected about 14,000")
        return [RawFile(dataset="provider-info", data=json.dumps(rows).encode(), ext="json", url=API)]

    def counties(self, df: pd.DataFrame) -> dict[str, str]:
        if not self.ctx or df.empty:
            return {}
        with self.ctx.conn.cursor() as cur:
            cur.execute("""
                select p.id, g.geo_id
                from unnest(%s::text[], %s::float8[], %s::float8[]) as p(id, lat, lon)
                join core.geography g on g.level = 'county' and g.geom is not null
                     and st_intersects(g.geom, st_setsrid(st_makepoint(p.lon, p.lat), 4326))""",
                        (df["id"].tolist(), df["lat"].tolist(), df["lon"].tolist()))
            return dict(cur.fetchall())

    def parse(self, raw: RawFile) -> Parsed:
        rows = json.loads(raw.data)
        df = pd.DataFrame(rows)
        keys = list(df.columns)
        c_id = pick(keys, "cms_certification_number_ccn", "federal_provider_number", "ccn")
        c_beds = pick(keys, "number_of_certified_beds")
        c_res = pick(keys, "average_number_of_residents_per_day")
        c_lat, c_lon = pick(keys, "latitude"), pick(keys, "longitude")
        c_date = pick(keys, "processing_date")
        if not all([c_id, c_beds, c_res, c_lat, c_lon]):
            raise ValueError(f"unexpected columns: {keys[:40]}")
        d = pd.DataFrame({"id": df[c_id].astype(str), "beds": pd.to_numeric(df[c_beds], errors="coerce"),
                          "res": pd.to_numeric(df[c_res], errors="coerce"),
                          "lat": pd.to_numeric(df[c_lat], errors="coerce"), "lon": pd.to_numeric(df[c_lon], errors="coerce")})
        d = d.dropna(subset=["lat", "lon"])
        processed = pd.to_datetime(df[c_date], errors="coerce").max() if c_date else pd.NaT
        period = (processed.date() if pd.notna(processed) else date.today()).replace(day=1)
        d["geo_id"] = d["id"].map(self.counties(d))
        placed = d[d["geo_id"].notna()]
        g = placed.groupby("geo_id")[["beds", "res"]].sum()
        parts = []
        for mid, col in (("nh_beds", "beds"), ("nh_residents", "res")):
            if mid in self.metrics:
                parts.append(pd.DataFrame({"metric_id": mid, "geo_id": g.index, "period": period,
                                           "value": g[col].round(0).values, "moe": None}))
        obs = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"])
        obs = self.keep_declared_levels(obs.reset_index(drop=True))
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=1000, min_places={"county": 1500}, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        p.notes = {"homes": int(len(df)), "placed": int(len(placed)), "beds": int(d["beds"].sum()),
                   "period": str(period)}
        return p
