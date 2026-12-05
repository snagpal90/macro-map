"""High-voltage grid access by county, from HIFLD electric substations.

HIFLD (DHS's open infrastructure data) closed its open portal in 2025; the substations layer lives on in a
mirror run by Oak Ridge National Lab, frozen at its last update (around 2022-23). We keep in-service
substations of 230 kV and up and compute, per county:
  - grid_hv_sub_km   distance from the county's center to the nearest 230 kV+ substation
  - grid_ehv_sub_km  the same for 345 kV+ ("extra-high voltage", what very large loads want)
  - grid_hv_subs     number of 230 kV+ substations inside the county
Large loads (data centers, fabs, big plants) need a high-voltage substation close by; distance is a rough
proxy for how hard and slow a new hookup is. Substation capacity and headroom aren't public.
The period is January 1 of the newest validation year in the data, so a refreshed mirror shows up as a new vintage.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

URL = "https://services.arcgis.com/njFNhDsUCentVYJW/ArcGIS/rest/services/Substations/FeatureServer/0/query"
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

    def fetch(self) -> list[RawFile]:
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
        return [RawFile(dataset="substations_230kv", data=json.dumps(rows).encode(), ext="json", url=URL)]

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
        df = pd.DataFrame(json.loads(raw.data))
        df.columns = [c.lower() for c in df.columns]
        df["kv"] = pd.to_numeric(df.get("max_volt"), errors="coerce")
        df["lat"] = pd.to_numeric(df.get("latitude"), errors="coerce")
        df["lon"] = pd.to_numeric(df.get("longitude"), errors="coerce")
        status = df.get("status", pd.Series("IN SERVICE", index=df.index)).astype(str).str.upper()
        subs = df[(df["kv"] >= MIN_KV) & (df["kv"] < 2000) & status.str.contains("IN SERVICE")
                  & df["lat"].between(17, 72) & df["lon"].between(-180, -60)]
        period = vintage(df)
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
        p.notes = {"substations_230kv_in_service": int(len(subs)),
                   "substations_345kv_in_service": int((subs["kv"] >= EHV_KV).sum()), "vintage": str(period)}
        return p
