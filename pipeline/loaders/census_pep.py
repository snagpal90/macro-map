"""Census Population Estimates (PEP): population and components of change for nation, states, metros, counties.

Files live at www2.census.gov/programs-surveys/popest/datasets/2020-<V>/... where V is the vintage year.
Each new vintage revises every year back to 2020, which the vintage store keeps.

Periods: population (a July 1 point estimate) is stored at July 1 of that year. Flows (births, deaths,
migration) cover July 1 of the prior year to June 30 and are stored at the period's start (July 1 prior year).
The 2020 flows cover only April-June 2020, so they are skipped.
"""
from __future__ import annotations

import io
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile

BASE = "https://www2.census.gov/programs-surveys/popest/datasets/2020-{v}"
FILES = {
    # dataset key -> path candidates (case has varied between vintages)
    "state": ["/state/totals/NST-EST{v}-ALLDATA.csv", "/state/totals/nst-est{v}-alldata.csv"],
    "county": ["/counties/totals/co-est{v}-alldata.csv", "/counties/totals/CO-EST{v}-ALLDATA.csv"],
    "cbsa": ["/metro/totals/cbsa-est{v}-alldata.csv", "/metro/totals/CBSA-EST{v}-ALLDATA.csv"],
}
# Net migration sits near zero in many places, and births and deaths are tiny in small counties, so routine Census
# revisions are large percentages (Vintage 2026 moved 84 state migration values by over 10%, population by 0.5% at
# most). Judge these flows against the place's population instead.
REVISION_BASE = {m: "pop_total" for m in ("pop_births", "pop_deaths", "pop_net_domestic_mig", "pop_net_intl_mig")}
EXPECT = {
    "state": Expectations(min_rows=100, min_places={"nation": 1, "state": 51}, revision_base=REVISION_BASE),
    "county": Expectations(min_rows=1000, min_places={"county": 3100}, revision_base=REVISION_BASE),
    "cbsa": Expectations(min_rows=1000, min_places={"cbsa": 900}, revision_base=REVISION_BASE),
}
# 2010s history: the Vintage 2020 files (2010-2020 series with components of change). Only years before
# the current decade's base are kept, so they never overwrite the 2020s vintages.
HIST_BASE = "https://www2.census.gov/programs-surveys/popest/datasets/2010-2020"
HIST_FILES = {
    "state": ["/state/totals/nst-est2020-alldata.csv", "/state/totals/NST-EST2020-alldata.csv"],
    "county": ["/counties/totals/co-est2020-alldata.csv", "/counties/totals/CO-EST2020-alldata.csv"],
    "cbsa": ["/metro/totals/cbsa-est2020-alldata.csv", "/metro/totals/CBSA-EST2020-alldata.csv"],
}
HIST_LAST_STOCK_YEAR = 2019   # July 1, 2019 population is the last 2010s point kept
HIST_LAST_FLOW_YEAR = 2020    # flows for July 2019 - June 2020
METRO_LSAD = {"Metropolitan Statistical Area", "Micropolitan Statistical Area"}


class CensusPepLoader(Loader):
    source_id = "census_pep"

    def __init__(self, *a, vintage: int | None = None, **kw):
        super().__init__(*a, **kw)
        self.vintage = vintage

    def candidate_vintages(self) -> list[int]:
        if self.vintage:
            return [self.vintage]
        y = date.today().year
        return [y, y - 1, y - 2]

    def fetch(self) -> list[RawFile]:
        out = []
        for key, paths in FILES.items():
            raw = self._fetch_newest(key, paths)
            if raw:
                out.append(raw)
        if not out:
            raise RuntimeError("No Census PEP files found for recent vintages")
        for key, paths in HIST_FILES.items():
            for p in paths:
                r = self.http.get(HIST_BASE + p, timeout=120)
                if r.status_code == 200 and len(r.content) > 1000:
                    out.append(RawFile(dataset=f"{key}-v2020h", data=r.content, ext="csv", url=HIST_BASE + p))
                    break
        return out

    def _fetch_newest(self, key: str, paths: list[str]) -> RawFile | None:
        for v in self.candidate_vintages():
            for p in paths:
                url = BASE.format(v=v) + p.format(v=v)
                r = self.http.get(url, timeout=120)
                if r.status_code == 200 and len(r.content) > 1000:
                    return RawFile(dataset=f"{key}-v{v}", data=r.content, ext="csv", url=url)
        return None

    def parse(self, raw: RawFile) -> Parsed:
        key, vtag = raw.dataset.split("-v")
        history = vtag.endswith("h")
        df = pd.read_csv(io.BytesIO(raw.data), dtype=str, encoding="latin-1")
        df.columns = [c.strip().upper() for c in df.columns]
        if key == "state":
            df = df[df["SUMLEV"].isin(["010", "040"])].copy()
            df["level"] = df["SUMLEV"].map({"010": "nation", "040": "state"})
            df["code"] = df.apply(lambda r: "US" if r["level"] == "nation" else r["STATE"].zfill(2), axis=1)
            df["name"] = df["NAME"]
            df["state_fips"] = df.apply(lambda r: None if r["level"] == "nation" else r["code"], axis=1)
        elif key == "county":
            df = df[df["SUMLEV"] == "050"].copy()
            df["level"] = "county"
            df["code"] = df["STATE"].str.zfill(2) + df["COUNTY"].str.zfill(3)
            df["name"] = df["CTYNAME"] + ", " + df["STNAME"]
            df["state_fips"] = df["STATE"].str.zfill(2)
        elif key == "cbsa":
            members = df[df["LSAD"].str.strip() == "County or equivalent"]
            xwalk = pd.DataFrame({"from_geo": "county:" + members["STCOU"].str.zfill(5),
                                  "to_geo": "cbsa:" + members["CBSA"].str.zfill(5),
                                  "weight": 1.0, "method": "membership"}).drop_duplicates()
            df = df[df["LSAD"].isin(METRO_LSAD)].copy()
            df["level"] = "cbsa"
            df["code"] = df["CBSA"].str.zfill(5)
            df["name"] = df["NAME"]
            df["state_fips"] = None
        else:
            raise ValueError(f"unknown PEP dataset {raw.dataset}")

        df["geo_id"] = df["level"] + ":" + df["code"]
        geos = df[["geo_id", "level", "code", "name", "state_fips"]].drop_duplicates("geo_id")

        frames = []
        for m in self.metrics.values():
            col = m.config["column"].upper()
            pat = re.compile(rf"^{col}(\d{{4}})$")
            year_cols = {c: int(pat.match(c).group(1)) for c in df.columns if pat.match(c)}
            if not year_cols:
                continue
            long = df.melt(id_vars=["geo_id"], value_vars=list(year_cols), var_name="col", value_name="value")
            long["year"] = long["col"].map(year_cols)
            if history:
                # 2010 flows cover only April-June 2010; 2020 stock belongs to the 2020s vintages
                if m.is_flow:
                    long = long[(long["year"] > 2010) & (long["year"] <= HIST_LAST_FLOW_YEAR)]
                else:
                    long = long[long["year"] <= HIST_LAST_STOCK_YEAR]
            elif m.is_flow:
                long = long[long["year"] > 2020]
            if m.is_flow:
                long["period"] = long["year"].map(lambda y: date(y - 1, 7, 1))
            else:
                long["period"] = long["year"].map(lambda y: date(y, 7, 1))
            long["metric_id"] = m.metric_id
            frames.append(long)
        obs = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        if not obs.empty:
            obs["value"] = pd.to_numeric(obs["value"], errors="coerce")
            obs["moe"] = None
            obs = self.keep_declared_levels(obs[["metric_id", "geo_id", "period", "value", "moe"]])
        exp = EXPECT[key]
        crosswalk = xwalk if key == "cbsa" and not history else None
        if history and key == "cbsa":
            exp = Expectations(min_rows=1000, min_places={"cbsa": 900})
        return Parsed(obs=obs, geos=geos, expectations=exp, crosswalk=crosswalk)
