"""BLS QCEW: employment and average weekly wage, all industries, for nation, states, metros and counties.

Uses the QCEW open-data "industry slice" for industry 10 (total, all industries): one CSV per quarter
covering every area. QCEW revises the prior four quarters, so each run re-checks the latest six
quarters; older quarters are fetched once to backfill history.
"""
from __future__ import annotations

import io
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

URL = "https://data.bls.gov/cew/data/api/{y}/{q}/industry/10.csv"
FIRST_YEAR = 2014
RECHECK_QUARTERS = 6
# agglvl_code -> geo level (Total Covered rows, own_code 0)
AGG = {"10": "nation", "50": "state", "40": "cbsa", "80": "cbsa", "70": "county"}


def quarter_start(y: int, q: int) -> date:
    return date(y, 3 * (q - 1) + 1, 1)


def all_quarters(today: date | None = None) -> list[tuple[int, int]]:
    today = today or date.today()
    out = []
    for y in range(FIRST_YEAR, today.year + 1):
        for q in range(1, 5):
            if quarter_start(y, q) < today:
                out.append((y, q))
    return out


def area_to_geo(area: str, level: str) -> str | None:
    if level == "nation":
        return "nation:US"
    if level == "state":
        return f"state:{area[:2]}"
    if level == "county":
        return f"county:{area}" if area.isdigit() and not area.endswith("999") else None
    if level == "cbsa":  # 'C3562' -> CBSA 35620
        return f"cbsa:{area[1:]}0" if area.startswith("C") else None
    return None


class BlsQcewLoader(Loader):
    source_id = "bls_qcew"

    def wanted_quarters(self) -> list[tuple[int, int]]:
        qs = all_quarters()
        if not self.ctx:
            return qs[-2:]
        have = self.ctx.existing_periods(list(self.metrics))
        recent = set(qs[-RECHECK_QUARTERS:])
        return [yq for yq in qs if yq in recent or quarter_start(*yq) not in have]

    def fetch(self) -> list[RawFile]:
        out = []
        for y, q in self.wanted_quarters():
            r = self.http.get(URL.format(y=y, q=q), timeout=180)
            if r.status_code == 404 or len(r.content) < 1000:
                continue  # not published yet
            r.raise_for_status()
            out.append(RawFile(dataset=f"{y}q{q}", data=r.content, ext="csv", url=URL.format(y=y, q=q)))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        df = pd.read_csv(io.BytesIO(raw.data), dtype=str)
        df = df[(df["own_code"] == "0") & (df["agglvl_code"].isin(AGG))].copy()
        df["level"] = df["agglvl_code"].map(AGG)
        df["geo_id"] = [area_to_geo(a, lv) for a, lv in zip(df["area_fips"], df["level"])]
        df = df[df["geo_id"].notna()]
        y, q = int(raw.dataset[:4]), int(raw.dataset[-1])
        period = quarter_start(y, q)
        suppressed = df["disclosure_code"].fillna("").str.strip().eq("N")
        emp = df[["month1_emplvl", "month2_emplvl", "month3_emplvl"]].apply(pd.to_numeric, errors="coerce").mean(axis=1)
        wage = pd.to_numeric(df["avg_wkly_wage"], errors="coerce")
        emp[suppressed] = None
        wage[suppressed] = None
        frames = []
        for mid, vals in (("qcew_employment", emp), ("qcew_avg_weekly_wage", wage)):
            if mid in self.metrics:
                frames.append(pd.DataFrame({"metric_id": mid, "geo_id": df["geo_id"].values, "period": period,
                                            "value": vals.values, "moe": None}))
        obs = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        obs = self.keep_declared_levels(obs.drop_duplicates(["metric_id", "geo_id", "period"])) if len(obs) else obs
        return Parsed(obs=obs, geos=empty_geos(),
                      expectations=Expectations(min_rows=1000, min_places={"state": 51, "county": 3000, "cbsa": 800},
                                                max_null_share=0.05))
