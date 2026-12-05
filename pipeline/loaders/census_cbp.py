"""Census County Business Patterns: data center establishments and jobs by county (NAICS 518210, "Computing
infrastructure providers, data processing, web hosting"). A rough data center footprint: it counts sites
and payroll jobs, not megawatts, and also includes hosting and processing firms that aren't data centers.
Published about 18 months after the reference year.
"""
from __future__ import annotations

import json
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

URL = "https://api.census.gov/data/{y}/cbp"
NAICS = "518210"
FIRST_YEAR = 2017
LEVELS = {"county": "county:*", "state": "state:*", "nation": "us:*"}


class CensusCbpLoader(Loader):
    source_id = "census_cbp"

    def wanted_years(self, today: date | None = None) -> list[int]:
        today = today or date.today()
        years = list(range(FIRST_YEAR, today.year))
        if not self.ctx:
            return years[-2:]
        have = {p.year for p in self.ctx.existing_periods(list(self.metrics))}
        return [y for y in years if y not in have]

    def fetch(self) -> list[RawFile]:
        out = []
        for y in self.wanted_years():
            payload = {}
            for var in ("NAICS2017", "NAICS2022"):   # newer years may switch to the 2022 industry codes
                payload = {}
                for lv, geo in LEVELS.items():
                    params = {"get": "ESTAB,EMP,NAME", "for": geo, var: NAICS}
                    if self.api_key:
                        params["key"] = self.api_key
                    r = self.http.get(URL.format(y=y), params=params, timeout=120)
                    if r.status_code in (204, 400, 404) or not r.text.strip().startswith("["):
                        payload = {}
                        break   # year not published yet (or not under this code system)
                    r.raise_for_status()
                    payload[lv] = r.json()
                if payload:
                    break
            if payload:
                out.append(RawFile(dataset=str(y), data=json.dumps(payload).encode(), ext="json", url=URL.format(y=y)))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        payload = json.loads(raw.data)
        rows = []
        for lv, table in payload.items():
            head, body = table[0], table[1:]
            df = pd.DataFrame(body, columns=head)
            if lv == "county":
                gid = "county:" + df["state"].str.zfill(2) + df["county"].str.zfill(3)
            elif lv == "state":
                gid = "state:" + df["state"].str.zfill(2)
            else:
                gid = pd.Series(["nation:US"] * len(df))
            rows.append(pd.DataFrame({"geo_id": gid.values, "estab": pd.to_numeric(df["ESTAB"], errors="coerce").values,
                                      "emp": pd.to_numeric(df["EMP"], errors="coerce").values}))
        df = pd.concat(rows, ignore_index=True)
        period = date(int(raw.dataset), 1, 1)
        frames = []
        if "dc_estabs" in self.metrics:
            e = df.dropna(subset=["estab"])
            frames.append(pd.DataFrame({"metric_id": "dc_estabs", "geo_id": e["geo_id"], "period": period,
                                        "value": e["estab"], "moe": None}))
        if "dc_jobs" in self.metrics:
            e = df[df["emp"] > 0]   # 0 means withheld
            frames.append(pd.DataFrame({"metric_id": "dc_jobs", "geo_id": e["geo_id"], "period": period,
                                        "value": e["emp"], "moe": None}))
        obs = self.keep_declared_levels(pd.concat(frames, ignore_index=True)) if frames else pd.DataFrame()
        return Parsed(obs=obs, geos=empty_geos(),
                      expectations=Expectations(min_rows=300, min_places={"state": 45, "county": 300},
                                                max_null_share=0.0))
