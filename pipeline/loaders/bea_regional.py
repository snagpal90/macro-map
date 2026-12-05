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
LEVELS = {"STATE": "state", "COUNTY": "county"}   # metros: aggregated from counties (BEA's MSA calls fail)
FIRST_YEAR = 2001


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
        self.failures = []
        if not self.api_key:
            raise RuntimeError("BEA_API_KEY is not set")
        out = []
        for m in self.metrics.values():
            table, line = m.config["table"], m.config["line"]
            for geo in LEVELS:
                params = dict(UserID=self.api_key, method="GetData", datasetname="Regional", TableName=table,
                              LineCode=line, GeoFips=geo, Year="ALL", ResultFormat="json")
                payload, content = self._call(params)
                if self._error(payload):
                    # large all-years requests sometimes fail; retry in 5-year chunks and merge
                    rows, errors = [], []
                    for years in self._year_chunks():
                        p2, _ = self._call(params | {"Year": ",".join(map(str, years))})
                        if self._error(p2):
                            errors.append(f"{years[0]}-{years[-1]}")
                        else:
                            rows += p2["BEAAPI"]["Results"]["Data"]
                    if not rows:
                        self.failures.append(f"{table} {geo}: {self._error(payload)}")
                        continue
                    content = json.dumps({"BEAAPI": {"Results": {"Data": rows}}, "chunk_errors": errors}).encode()
                out.append(RawFile(dataset=f"{m.metric_id}-{geo}", data=content, ext="json",
                                   url=f"{API}?TableName={table}&LineCode={line}&GeoFips={geo}"))
        if self.failures and not out:
            raise RuntimeError("; ".join(self.failures))
        return out

    failures: list[str]

    def _call(self, params: dict):
        r = self.get(API, **params)
        return r.json(), r.content

    @staticmethod
    def _error(payload: dict):
        b = payload.get("BEAAPI", {})
        return b.get("Results", {}).get("Error") or b.get("Error")

    @staticmethod
    def _year_chunks() -> list[list[int]]:
        years = list(range(2001, date.today().year))
        return [years[i:i + 5] for i in range(0, len(years), 5)]

    def parse(self, raw: RawFile) -> Parsed:
        metric_id, geo = raw.dataset.rsplit("-", 1)
        level = LEVELS[geo]
        rows = json.loads(raw.data)["BEAAPI"]["Results"]["Data"]
        recs = []
        for d in rows:
            gid = geo_id(d["GeoFips"], level)
            if gid is None or not str(d.get("TimePeriod", "")).isdigit() or int(d["TimePeriod"]) < FIRST_YEAR:
                continue
            v = str(d.get("DataValue", "")).replace(",", "").strip()
            try:
                val = float(v) * (10 ** int(d.get("UNIT_MULT") or 0))
            except ValueError:
                val = None  # (D) suppressed, (NA) not available
            recs.append((metric_id, gid, date(int(d["TimePeriod"]), 1, 1), val))
        obs = pd.DataFrame(recs, columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
        obs = self.keep_declared_levels(obs) if len(obs) else obs
        need = {"state": {"state": 50}, "county": {"county": 3000}}[level]
        return Parsed(obs=obs, geos=empty_geos(),
                      expectations=Expectations(min_rows=100, min_places=need, max_null_share=0.05))
