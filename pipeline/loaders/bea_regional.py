"""BEA Regional accounts: real GDP (CAGDP9) and personal income (CAINC1) for nation, states, metros, counties.

One API call per table and geography level, all years. BEA revises several prior years each December,
which the vintage store keeps.
"""
from __future__ import annotations

import json
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

API = "https://apps.bea.gov/api/data/"
LEVELS = {"STATE": "state", "MSA": "cbsa", "COUNTY": "county"}


def geo_id(fips: str, level: str) -> str | None:
    fips = fips.strip()
    if fips == "00000":
        return "nation:US"
    if level == "state":
        return f"state:{fips[:2]}" if fips.endswith("000") and fips[:2] < "57" else None
    if level == "county":
        return f"county:{fips}" if not fips.endswith("000") else None
    if level == "cbsa":
        return f"cbsa:{fips}"
    return None


class BeaRegionalLoader(Loader):
    source_id = "bea_regional"

    def fetch(self) -> list[RawFile]:
        if not self.api_key:
            raise RuntimeError("BEA_API_KEY is not set")
        out = []
        for m in self.metrics.values():
            table, line = m.config["table"], m.config["line"]
            for geo in LEVELS:
                params = dict(UserID=self.api_key, method="GetData", datasetname="Regional", TableName=table,
                              LineCode=line, GeoFips=geo, Year="ALL", ResultFormat="json")
                r = self.get(API, **params)
                payload = r.json()
                err = payload.get("BEAAPI", {}).get("Results", {}).get("Error") or payload.get("BEAAPI", {}).get("Error")
                if err:
                    raise RuntimeError(f"BEA {table} {geo}: {err}")
                out.append(RawFile(dataset=f"{m.metric_id}-{geo}", data=r.content, ext="json",
                                   url=f"{API}?TableName={table}&LineCode={line}&GeoFips={geo}"))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        metric_id, geo = raw.dataset.rsplit("-", 1)
        level = LEVELS[geo]
        rows = json.loads(raw.data)["BEAAPI"]["Results"]["Data"]
        recs = []
        for d in rows:
            gid = geo_id(d["GeoFips"], level)
            if gid is None or not str(d.get("TimePeriod", "")).isdigit():
                continue
            v = str(d.get("DataValue", "")).replace(",", "").strip()
            try:
                val = float(v) * (10 ** int(d.get("UNIT_MULT") or 0))
            except ValueError:
                val = None  # (D) suppressed, (NA) not available
            recs.append((metric_id, gid, date(int(d["TimePeriod"]), 1, 1), val))
        obs = pd.DataFrame(recs, columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
        obs = self.keep_declared_levels(obs) if len(obs) else obs
        need = {"state": {"state": 50}, "county": {"county": 3000}, "cbsa": {"cbsa": 380}}[level]
        return Parsed(obs=obs, geos=empty_geos(),
                      expectations=Expectations(min_rows=100, min_places=need, max_null_share=0.05))
