"""High-voltage grid access by county, from HIFLD transmission lines and substations.

HIFLD (DHS's open infrastructure data) closed its open portal in 2025; its layers live on in mirrors, frozen at
their last update (lines: Dec 2021 national file, ~90k segments; substations: an ORNL layer that is incomplete).
Substations are where lines end, so we take the end points of every 230 kV+ line (merged within ~500 m) as
substation locations, add the ORNL substations, and compute per county:
  - grid_hv_sub_km   distance from the county's center to the nearest 230 kV+ substation
  - grid_ehv_sub_km  the same for 345 kV+ ("extra-high voltage", what very large loads want)
  - grid_hv_subs     number of 230 kV+ substations inside the county
Large loads (data centers, fabs, big plants) need a high-voltage substation close by; distance is a rough
proxy for how hard and slow a new hookup is. Substation capacity and headroom aren't public.
The period is the lines file date (Dec 2021); without lines, Jan 1 of the substations' newest validation year.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

URL = "https://services.arcgis.com/njFNhDsUCentVYJW/ArcGIS/rest/services/Substations/FeatureServer/0/query"
LINE_SOURCES = [
    "https://services2.arcgis.com/wdQEqhSQSuYA89VW/ArcGIS/rest/services/ElectricTransLines12012021/FeatureServer/0/query",
    "https://maps.nccs.nasa.gov/mapping/rest/services/hifld_open/energy/FeatureServer/21/query",
]
FIELDS = "OBJECTID,NAME,MAX_VOLT,STATUS,LATITUDE,LONGITUDE,LINES,VAL_DATE,SOURCEDATE"
MIN_KV = 230
EHV_KV = 345
PAGE = 2000
FALLBACK_YEAR = 2022


def vintage(subs: pd.DataFrame) -> date:
    """Jan 1 of the newest validation/source year (epoch ms in the service), or the fallback."""
    years = []
    for c in ("val_date", "sourcedate"):
        if c in subs:
            ms = pd.to_numeric(subs[c], errors="coerce").dropna()
            ms = ms[(ms > 0) & (ms < 4e12)]
            if len(ms):
                years.append(datetime.fromtimestamp(ms.quantile(0.99) / 1000, tz=timezone.utc).year)
    y = max(years) if years else FALLBACK_YEAR
    return date(min(y, date.today().year), 1, 1)


class HifldGridLoader(Loader):
    source_id = "hifld_grid"

    def line_ends(self) -> list[list[float]]:
        """[kv, lon0, lat0, lon1, lat1] for every 230 kV+ line, from the first mirror that answers."""
        for url in LINE_SOURCES:
            out, off = [], 0
            try:
                while True:
                    r = self.http.get(url, timeout=180, params={
                        "where": f"VOLTAGE >= {MIN_KV}", "outFields": "VOLTAGE", "returnGeometry": "true",
                        "outSR": 4326, "maxAllowableOffset": 0.02, "geometryPrecision": 4,
                        "resultOffset": off, "resultRecordCount": 1000, "f": "json"})
                    js = r.json()
                    if "error" in js:
                        raise RuntimeError(js["error"])
                    feats = js.get("features", [])
                    for f in feats:
                        a = {k.lower(): v for k, v in (f.get("attributes") or {}).items()}
                        paths = (f.get("geometry") or {}).get("paths") or []
                        if paths and paths[0] and (a.get("voltage") or 0) >= MIN_KV:
                            p0, p1 = paths[0][0], paths[-1][-1]
                            out.append([a["voltage"], p0[0], p0[1], p1[0], p1[1]])
                    if not feats or (len(feats) < 1000 and not js.get("exceededTransferLimit")):
                        break
                    off += len(feats)
                if len(out) > 1000:
                    print(f"HIFLD lines: {len(out)} segments of {MIN_KV} kV+ from {url}")
                    return out
                print(f"::warning::HIFLD lines: only {len(out)} segments from {url}")
            except Exception as e:  # noqa: BLE001
                print(f"::warning::HIFLD lines: {url} failed ({e})")
        return []

    def fetch(self) -> list[RawFile]:
        lines = self.line_ends()
        rows, off = [], 0
        while True:
            r = self.get(URL, where=f"MAX_VOLT >= {MIN_KV}", outFields=FIELDS, returnGeometry="false",
                         orderByFields="OBJECTID", resultOffset=off, resultRecordCount=PAGE, f="json")
            js = r.json()
            if "error" in js:
                raise RuntimeError(f"HIFLD substations: {js['error']}")
            feats = js.get("features", [])
            rows += [f.get("attributes", {}) for f in feats]
            if len(feats) < PAGE and not js.get("exceededTransferLimit"):
                break
            if not feats:
                break
            off += len(feats)
        return [RawFile(dataset="grid_230kv", data=json.dumps({"subs": rows, "lines": lines}).encode(), ext="json", url=URL)]

    def distances(self, subs: pd.DataFrame) -> pd.DataFrame:
        """county geo_id -> nearest 230+/345+ substation km and count inside, computed in PostGIS."""
        with self.ctx.conn.cursor() as cur:
            cur.execute("drop table if exists pg_temp._subs")
            cur.execute("create temp table _subs (kv float8, pt geometry(Point, 4326))")
            cur.execute("""insert into _subs select kv, st_setsrid(st_makepoint(lon, lat), 4326)
                           from unnest(%s::float8[], %s::float8[], %s::float8[]) as t(kv, lat, lon)""",
                        (subs["kv"].tolist(), subs["lat"].tolist(), subs["lon"].tolist()))
            cur.execute("create index on _subs using gist (pt)")
            cur.execute("analyze _subs")
            cur.execute("""
                with c as (
                    select geo_id, geom, coalesce(centroid, st_pointonsurface(geom)) as ctr
                    from core.geography where level = 'county' and geom is not null)
                select c.geo_id,
                       (select st_distance(c.ctr::geography, s.pt::geography) / 1000
                          from _subs s order by s.pt <-> c.ctr limit 1) as hv_km,
                       (select st_distance(c.ctr::geography, s.pt::geography) / 1000
                          from _subs s where s.kv >= %s order by s.pt <-> c.ctr limit 1) as ehv_km,
                       (select count(*) from _subs s where st_intersects(c.geom, s.pt)) as n
                from c""", (EHV_KV,))
            out = pd.DataFrame(cur.fetchall(), columns=["geo_id", "hv_km", "ehv_km", "n"])
            cur.execute("drop table if exists pg_temp._subs")
            return out

    def parse(self, raw: RawFile) -> Parsed:
        js = json.loads(raw.data)
        if isinstance(js, list):    # older archive format: substations only
            js = {"subs": js, "lines": []}
        df = pd.DataFrame(js["subs"]) if js["subs"] else pd.DataFrame(columns=["MAX_VOLT", "LATITUDE", "LONGITUDE"])
        df.columns = [c.lower() for c in df.columns]
        df["kv"] = pd.to_numeric(df.get("max_volt"), errors="coerce")
        df["lat"] = pd.to_numeric(df.get("latitude"), errors="coerce")
        df["lon"] = pd.to_numeric(df.get("longitude"), errors="coerce")
        status = df.get("status", pd.Series("IN SERVICE", index=df.index)).astype(str).str.upper()
        subs = df[(df["kv"] >= MIN_KV) & (df["kv"] < 2000) & status.str.contains("IN SERVICE")
                  & df["lat"].between(17, 72) & df["lon"].between(-180, -60)]
        # line end points, merged on a ~500 m grid, keeping the highest voltage that ends there
        ends = pd.DataFrame([(kv, x, y) for kv, x0, y0, x1, y1 in js["lines"] for x, y in ((x0, y0), (x1, y1))],
                            columns=["kv", "lon", "lat"])
        n_ends = 0
        if len(ends):
            ends["k"] = (ends["lon"] / 0.005).round().astype(int).astype(str) + "," + (ends["lat"] / 0.005).round().astype(int).astype(str)
            ends = ends.groupby("k").agg(kv=("kv", "max"), lon=("lon", "mean"), lat=("lat", "mean")).reset_index(drop=True)
            ends = ends[ends["lat"].between(17, 72) & ends["lon"].between(-180, -60)]
            n_ends = len(ends)
            subs = pd.concat([subs[["kv", "lat", "lon"]], ends[["kv", "lat", "lon"]]], ignore_index=True)
        period = vintage(df) if not js["lines"] else date(2021, 12, 1)
        obs = pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"])
        if self.ctx and len(subs):
            d = self.distances(subs)
            frames = []
            for mid, col in (("grid_hv_sub_km", "hv_km"), ("grid_ehv_sub_km", "ehv_km"), ("grid_hv_subs", "n")):
                if mid in self.metrics:
                    v = pd.to_numeric(d[col], errors="coerce").round(1)
                    frames.append(pd.DataFrame({"metric_id": mid, "geo_id": d["geo_id"], "period": period,
                                                "value": v, "moe": None}))
            obs = self.keep_declared_levels(pd.concat(frames, ignore_index=True).dropna(subset=["value"]))
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=3000, min_places={"county": 3000}, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        p.notes = {"points_230kv": int(len(subs)), "line_end_points": n_ends,
                   "substations_345kv_in_service": int((subs["kv"] >= EHV_KV).sum()), "vintage": str(period)}
        return p
