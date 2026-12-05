"""Census Building Permits Survey: housing units authorized, annual, every county.

Annual county files (coYYYYa.txt) cover all counties with permit-issuing places; the monthly county files
cover only about 900 monthly reporters, so they are not used. Columns after the county name come in
(buildings, units, value) triples for 1-unit, 2-unit, 3-4 unit and 5+ unit structures.
"""
from __future__ import annotations

import io
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

URL = "https://www2.census.gov/econ/bps/County/co{y}a.txt"
FIRST_YEAR = 2000
UNITS_COLS = {"1": 7, "2": 10, "3_4": 13, "5plus": 16}


class CensusBpsLoader(Loader):
    source_id = "census_bps"

    def wanted_years(self) -> list[int]:
        last = date.today().year - 1
        years = list(range(FIRST_YEAR, last + 1))
        if not self.ctx:
            return years[-2:]
        have = {p.year for p in self.ctx.existing_periods(list(self.metrics))}
        return [y for y in years if y not in have or y >= last - 1]

    def fetch(self) -> list[RawFile]:
        out = []
        for y in self.wanted_years():
            r = self.http.get(URL.format(y=y), timeout=120)
            if r.status_code == 200 and len(r.content) > 10000:
                out.append(RawFile(dataset=str(y), data=r.content, ext="txt", url=URL.format(y=y)))
        if not out and self.wanted_years():
            raise RuntimeError("No Census building permit county files found")
        return out

    def parse(self, raw: RawFile) -> Parsed:
        df = pd.read_csv(io.BytesIO(raw.data), header=None, skiprows=2, dtype=str, encoding="latin-1")
        df = df[df[1].fillna("").str.strip().str.fullmatch(r"\d{1,2}") & df[2].fillna("").str.strip().str.fullmatch(r"\d{1,3}")]
        geo = "county:" + df[1].str.strip().str.zfill(2) + df[2].str.strip().str.zfill(3)
        units = {k: pd.to_numeric(df[c], errors="coerce").fillna(0) for k, c in UNITS_COLS.items()}
        period = date(int(raw.dataset), 1, 1)
        frames = []
        if "permits_units" in self.metrics:
            frames.append(pd.DataFrame({"metric_id": "permits_units", "geo_id": geo.values, "period": period,
                                        "value": sum(units.values()).values, "moe": None}))
        if "permits_units_5plus" in self.metrics:
            frames.append(pd.DataFrame({"metric_id": "permits_units_5plus", "geo_id": geo.values, "period": period,
                                        "value": units["5plus"].values, "moe": None}))
        obs = pd.concat(frames, ignore_index=True).drop_duplicates(["metric_id", "geo_id", "period"])
        return Parsed(obs=self.keep_declared_levels(obs), geos=empty_geos(),
                      expectations=Expectations(min_rows=1000, min_places={"county": 2500}))
