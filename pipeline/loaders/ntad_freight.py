"""Distance from each county to freight infrastructure, from the BTS National Transportation Atlas Database.

  freight_ramp_km     to the nearest rail intermodal terminal (TOFC/COFC: containers and trailers on flatcars)
  freight_port_km     to the nearest USACE principal port handling 1 million+ tons of foreign trade a year
  freight_airport_km  to the nearest FAA Part 139 Class I airport (certificated for scheduled large-airline service)
Distances are straight lines from the county's center, in km. The period is the month of the newest edit to the
three source layers.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

NTAD = "https://services.arcgis.com/xOi1kZaI0eWDREZv/ArcGIS/rest/services/{}/FeatureServer/0"
LAYERS = {
    "ramps": (NTAD.format("NTAD_Intermodal_Freight_Facilities_Rail_TOFC_COFC"), "1=1", "TERMINAL,LAT,LON"),
    "ports": ("https://geo.dot.gov/server/rest/services/hosted/principal_ports_view/FeatureServer/0", "1=1",
              "portname,total,foreign_"),
    "airports": (NTAD.format("NTAD_Aviation_Facilities"), "FAR_139_TYPE_CODE IS NOT NULL AND FAR_139_TYPE_CODE <> ''",
                 "ARPT_ID,FAR_139_TYPE_CODE,LAT_DECIMAL,LONG_DECIMAL"),
}
MIN_PORT_FOREIGN_TONS = 1_000_000
METRIC = {"freight_ramp_km": "ramps", "freight_port_km": "ports", "freight_airport_km": "airports"}


def is_class_i(code) -> bool:
    """Part 139 class from codes like 'I A', 'I E', 'II B', 'III', 'IV': Class I serves scheduled large carriers."""
    return str(code or "").strip().split(" ")[0].upper() == "I"


class NtadFreightLoader(Loader):
    source_id = "ntad_freight"

    def _points(self, url: str, where: str, fields: str) -> list[dict]:
        out, off, centroid = [], 0, "true"
        while True:
            r = self.get(url + "/query", where=where, outFields=fields, returnGeometry="true", returnCentroid=centroid,
                         outSR=4326, resultOffset=off, resultRecordCount=1000, f="json")
            js = r.json()
            if "error" in js and centroid == "true" and "centroid" in json.dumps(js["error"]).lower():
                centroid = "false"   # point layers reject the centroid option; ask again without it
                continue
            if "error" in js:
                raise RuntimeError(f"NTAD {url}: {js['error']}")
            feats = js.get("features", [])
            for f in feats:
                a = {k.lower(): v for k, v in (f.get("attributes") or {}).items()}
                g = f.get("geometry") or {}
                c = f.get("centroid") or {}
                if "x" in g:
                    a["lon"], a["lat"] = g["x"], g["y"]
                elif "x" in c:
                    a["lon"], a["lat"] = c["x"], c["y"]
                elif g.get("rings"):
                    ring = g["rings"][0]
                    a["lon"], a["lat"] = sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring)
                out.append(a)
            if not feats or (len(feats) < 1000 and not js.get("exceededTransferLimit")):
                return out
            off += len(feats)

    def _edited(self, url: str) -> int | None:
        try:
            js = self.get(url, f="json").json()
            return (js.get("editingInfo") or {}).get("lastEditDate") or (js.get("editingInfo") or {}).get("dataLastEditDate")
        except Exception:  # noqa: BLE001
            return None

    def fetch(self) -> list[RawFile]:
        payload = {k: self._points(url, where, fields) for k, (url, where, fields) in LAYERS.items()}
        payload["edited_ms"] = [e for e in (self._edited(u) for u, _, _ in LAYERS.values()) if e]
        return [RawFile(dataset="ntad_points", data=json.dumps(payload).encode(), ext="json", url=NTAD.format("NTAD"))]

    def nearest(self, pts: dict[str, pd.DataFrame]) -> pd.DataFrame:
        with self.ctx.conn.cursor() as cur:
            cur.execute("drop table if exists pg_temp._fpts")
            cur.execute("create temp table _fpts (kind text, pt geometry(Point, 4326))")
            for kind, df in pts.items():
                cur.execute("""insert into _fpts select %s, st_setsrid(st_makepoint(lon, lat), 4326)
                               from unnest(%s::float8[], %s::float8[]) as t(lon, lat)""",
                            (kind, df["lon"].tolist(), df["lat"].tolist()))
            cur.execute("create index on _fpts using gist (pt)")
            cur.execute("analyze _fpts")
            cols = ", ".join(f"""(select st_distance(c.ctr::geography, s.pt::geography) / 1000 from _fpts s
                                   where s.kind = '{k}' order by s.pt <-> c.ctr limit 1) as {k}""" for k in pts)
            cur.execute(f"""with c as (select geo_id, coalesce(centroid, st_pointonsurface(geom)) as ctr
                                       from core.geography where level = 'county' and geom is not null)
                            select geo_id, {cols} from c""")
            out = pd.DataFrame(cur.fetchall(), columns=["geo_id", *pts])
            cur.execute("drop table if exists pg_temp._fpts")
            return out

    def parse(self, raw: RawFile) -> Parsed:
        js = json.loads(raw.data)
        frames = {k: pd.DataFrame(js.get(k) or []) for k in LAYERS}
        for k, df in frames.items():
            for c, alt in (("lon", "long_decimal"), ("lat", "lat_decimal")):
                df[c] = pd.to_numeric(df[c] if c in df else df.get(alt), errors="coerce") if len(df) else pd.Series(dtype=float)
            frames[k] = df[df["lat"].between(17, 72) & df["lon"].between(-180, -60)] if len(df) else df
        ports = frames["ports"]
        frames["ports"] = ports[pd.to_numeric(ports.get("foreign_"), errors="coerce").fillna(0) >= MIN_PORT_FOREIGN_TONS]
        air = frames["airports"]
        frames["airports"] = air[air.get("far_139_type_code", pd.Series(dtype=str)).map(is_class_i)] if len(air) else air
        ms = max(js.get("edited_ms") or [0])
        period = (datetime.fromtimestamp(ms / 1000, tz=timezone.utc).date() if ms else date.today()).replace(day=1)
        obs = pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"])
        usable = {k: df for k, df in frames.items() if len(df) >= 20}
        if self.ctx and usable:
            d = self.nearest(usable)
            parts = []
            for mid, kind in METRIC.items():
                if mid in self.metrics and kind in d:
                    parts.append(pd.DataFrame({"metric_id": mid, "geo_id": d["geo_id"], "period": period,
                                               "value": pd.to_numeric(d[kind], errors="coerce").round(1), "moe": None}))
            if parts:
                obs = self.keep_declared_levels(pd.concat(parts, ignore_index=True).dropna(subset=["value"]))
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=3000, min_places={"county": 3000}, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        p.notes = {"ramps": int(len(frames["ramps"])), "ports_1m_foreign_tons": int(len(frames["ports"])),
                   "class_i_airports": int(len(frames["airports"])), "period": str(period)}
        return p
