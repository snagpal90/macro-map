"""Realtor.com monthly residential listings data (free research files, no key).

One CSV per geography (country, state, metro, county), updated early each month for the month before.
We keep the momentum signals for for-sale housing: active listings, new listings, median days on market and the
share of listings with a price cut. History from 2019 to keep the database small. Realtor.com flags months where
its data sources changed (quality_flag = 1); those values are kept, the flag is noted in the release notes.
"""
from __future__ import annotations

import io
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos
from .zillow import STATE_FIPS

BASE = "https://econdata.s3-us-west-2.amazonaws.com/Reports/Core/RDC_Inventory_Core_Metrics_{g}_History.csv"
FILES = {"nation": "Country", "state": "State", "cbsa": "Metro", "county": "County"}
COLS = {
    "rdc_active_listings": "active_listing_count",
    "rdc_new_listings": "new_listing_count",
    "rdc_days_on_market": "median_days_on_market",
    "rdc_price_cut_share": "price_reduced_share",
}
FIRST = 201901


class RealtorLoader(Loader):
    source_id = "realtor"

    def levels(self) -> list[str]:
        want = set()
        for m in self.metrics.values():
            want |= set(m.levels)
        return [lv for lv in FILES if lv in want]

    def fetch(self) -> list[RawFile]:
        out = []
        for lv in self.levels():
            url = BASE.format(g=FILES[lv])
            r = self.http.get(url, timeout=300)
            r.raise_for_status()
            out.append(RawFile(dataset=lv, data=r.content, ext="csv", url=url))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        lv = raw.dataset
        df = pd.read_csv(io.BytesIO(raw.data), dtype=str)
        df = df[pd.to_numeric(df["month_date_yyyymm"], errors="coerce") >= FIRST]
        if lv == "nation":
            df["geo_id"] = "nation:US"
        elif lv == "state":
            df["geo_id"] = df["state"].map(lambda n: f"state:{STATE_FIPS[n]}" if n in STATE_FIPS else None)
        elif lv == "cbsa":
            df["geo_id"] = "cbsa:" + df["cbsa_code"].str.zfill(5)
        else:
            df["geo_id"] = "county:" + df["county_fips"].str.zfill(5)
        if self.ctx and lv in ("cbsa", "county"):
            known = {f"{lv}:{c}" for c in self.ctx.geo_codes(lv)}
            df.loc[~df["geo_id"].isin(known), "geo_id"] = None
        unmatched = int(df["geo_id"].isna().sum())
        df = df[df["geo_id"].notna()]
        ym = df["month_date_yyyymm"].astype(int)
        df["period"] = [date(v // 100, v % 100, 1) for v in ym]
        frames = []
        for mid, col in COLS.items():
            if mid not in self.metrics or col not in df.columns:
                continue
            v = pd.to_numeric(df[col], errors="coerce")
            if mid == "rdc_price_cut_share":
                v = v * 100   # share -> percent
            frames.append(pd.DataFrame({"metric_id": mid, "geo_id": df["geo_id"].values, "period": df["period"].values,
                                        "value": v.round(2).values, "moe": None}))
        obs = pd.concat(frames, ignore_index=True).dropna(subset=["value"])
        obs = obs.drop_duplicates(["metric_id", "geo_id", "period"])
        obs = self.keep_declared_levels(obs.reset_index(drop=True))
        need = {"nation": {}, "state": {"state": 50}, "cbsa": {"cbsa": 500}, "county": {"county": 1500}}[lv]
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=50, min_places=need, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        flagged = df[pd.to_numeric(df.get("quality_flag"), errors="coerce") == 1] if "quality_flag" in df else df.iloc[:0]
        p.notes = {"unmatched_regions": unmatched, "latest_month": str(max(df["period"])) if len(df) else None,
                   "quality_flagged_rows": int(len(flagged))}
        return p
