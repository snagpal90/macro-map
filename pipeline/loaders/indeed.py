"""Indeed Hiring Lab job postings index (free, no key; github.com/hiring-lab/job_postings_tracker).

Daily, seasonally adjusted index of job postings on Indeed, February 1, 2020 = 100, for the US, states and metros
of 500k+ people. The files are refreshed weekly and the whole history is revised when the seasonal adjustment
changes, so each pull replaces the stored history. We store weekly averages (weeks ending Friday) from 2023 on.
"""
from __future__ import annotations

import io
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos
from .defense import STATE_FIPS as ABBR_FIPS

BASE = "https://raw.githubusercontent.com/hiring-lab/job_postings_tracker/master/US/"
FILES = {"nation": "aggregate_job_postings_US.csv", "state": "state_job_postings_us.csv",
         "cbsa": "metro_job_postings_us.csv"}
METRIC = "indeed_postings_index"
FIRST = date(2023, 1, 1)


class IndeedLoader(Loader):
    source_id = "indeed"

    def fetch(self) -> list[RawFile]:
        levels = set(self.metrics[METRIC].levels) if METRIC in self.metrics else set()
        out = []
        for lv, f in FILES.items():
            if lv in levels:
                r = self.get(BASE + f)
                out.append(RawFile(dataset=lv, data=r.content, ext="csv", url=BASE + f))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        lv = raw.dataset
        df = pd.read_csv(io.BytesIO(raw.data), dtype=str)
        if lv == "nation":
            df = df[df["variable"].str.strip().str.lower() == "total postings"]
            df["geo_id"], df["v"] = "nation:US", df["indeed_job_postings_index_SA"]
        elif lv == "state":
            df["geo_id"] = df["state"].str.upper().map(lambda a: f"state:{ABBR_FIPS[a]}" if a in ABBR_FIPS else None)
            df["v"] = df["indeed_job_postings_index"]
        else:
            df["geo_id"] = "cbsa:" + df["cbsa_code"].str.zfill(5)
            df["v"] = df["indeed_job_postings_index"]
        if self.ctx and lv == "cbsa":
            known = {f"cbsa:{c}" for c in self.ctx.geo_codes("cbsa")}
            df.loc[~df["geo_id"].isin(known), "geo_id"] = None
        unmatched = int(df["geo_id"].isna().sum())
        df = df[df["geo_id"].notna()].copy()
        df["d"] = pd.to_datetime(df["date"], errors="coerce")
        df["v"] = pd.to_numeric(df["v"], errors="coerce")
        df = df.dropna(subset=["d", "v"])
        df = df[df["d"] >= pd.Timestamp(FIRST)]
        # weekly averages, weeks ending Friday; drop a final week with fewer than 5 days in it
        df["wk"] = df["d"].dt.to_period("W-FRI").dt.end_time.dt.normalize()
        g = df.groupby(["geo_id", "wk"])["v"].agg(["mean", "count"]).reset_index()
        last = g["wk"].max()
        g = g[(g["wk"] < last) | (g["count"] >= 5)]
        obs = pd.DataFrame({"metric_id": METRIC, "geo_id": g["geo_id"], "period": g["wk"].dt.date,
                            "value": g["mean"].round(2), "moe": None})
        obs = self.keep_declared_levels(obs.reset_index(drop=True))
        need = {"nation": {}, "state": {"state": 50}, "cbsa": {"cbsa": 300}}[lv]
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=50, min_places=need, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        p.notes = {"unmatched_regions": unmatched, "latest_day": str(df["d"].max().date()) if len(df) else None}
        return p
