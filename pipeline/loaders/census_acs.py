"""Census American Community Survey 5-year estimates: median household income, median gross rent and
median home value (owner-reported), for nation, states, metros and counties.

A "2024" 5-year estimate pools surveys from 2020 to 2024, so it trails fast-moving markets; we store it at the
end year. Each value comes with a margin of error, kept in the moe column.
"""
from __future__ import annotations

import json
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

URL = "https://api.census.gov/data/{y}/acs/acs5"
FIRST_YEAR = 2012
VARS = {"acs_median_hh_income": "B19013_001", "acs_median_gross_rent": "B25064_001", "acs_median_home_value": "B25077_001"}
GEOS = {
    "nation": {"for": "us:1"},
    "state": {"for": "state:*"},
    "cbsa": {"for": "metropolitan statistical area/micropolitan statistical area:*"},
    "county": {"for": "county:*"},
}


class CensusAcsLoader(Loader):
    source_id = "census_acs5"

    def wanted_years(self, today: date | None = None) -> list[int]:
        today = today or date.today()
        years = list(range(FIRST_YEAR, today.year))
        if not self.ctx:
            return years[-2:]
        have = {p.year for p in self.ctx.existing_periods(list(self.metrics))}
        return [y for y in years if y not in have]

    def fetch(self) -> list[RawFile]:
        cols = [VARS[m] + s for m in VARS if m in self.metrics for s in ("E", "M")]
        out = []
        for y in self.wanted_years():
            payload = {}
            for lv, geo in GEOS.items():
                params = {"get": ",".join(["NAME"] + cols), **geo}
                if self.api_key:
                    params["key"] = self.api_key
                r = self.http.get(URL.format(y=y), params=params, timeout=180)
                if r.status_code in (204, 400, 404) or not r.text.strip().startswith("["):
                    payload = {}
                    break   # that year isn't published yet
                r.raise_for_status()
                payload[lv] = r.json()
            if payload:
                out.append(RawFile(dataset=str(y), data=json.dumps(payload).encode(), ext="json", url=URL.format(y=y)))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        payload = json.loads(raw.data)
        period = date(int(raw.dataset), 1, 1)
        frames = []
        for lv, table in payload.items():
            df = pd.DataFrame(table[1:], columns=table[0])
            if lv == "nation":
                gid = pd.Series(["nation:US"] * len(df))
            elif lv == "state":
                gid = "state:" + df["state"].str.zfill(2)
            elif lv == "county":
                gid = "county:" + df["state"].str.zfill(2) + df["county"].str.zfill(3)
            else:
                gid = "cbsa:" + df[[c for c in df.columns if c.startswith("metropolitan")][0]].str.zfill(5)
            for mid, v in VARS.items():
                if mid not in self.metrics or v + "E" not in df.columns:
                    continue
                est = pd.to_numeric(df[v + "E"], errors="coerce")
                moe = pd.to_numeric(df.get(v + "M"), errors="coerce") if v + "M" in df.columns else None
                est = est.where(est > 0)            # negative codes mean "not available"
                if moe is not None:
                    moe = moe.where(moe >= 0)
                frames.append(pd.DataFrame({"metric_id": mid, "geo_id": gid.values, "period": period,
                                            "value": est.values, "moe": moe.values if moe is not None else None}))
        obs = pd.concat(frames, ignore_index=True).dropna(subset=["value"])
        obs = self.keep_declared_levels(obs)
        return Parsed(obs=obs, geos=empty_geos(),
                      expectations=Expectations(min_rows=3000, min_places={"state": 50, "county": 3000, "cbsa": 800},
                                                max_null_share=0.0))
