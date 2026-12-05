"""Apartment List rent estimates (new-lease rents from their listings), monthly, national to county.

The CSV link changes every month, so it is found on the data page. Rows carry a FIPS code for states,
metros (CBSA code) and counties, one column per month (YYYY_MM), and a bed_size column ('overall' kept).
"""
from __future__ import annotations

import io
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

PAGE = "https://www.apartmentlist.com/research/category/data-rent-estimates"
CSV_LINK = re.compile(r'https?://[^"\'\s>]+Rent_Estimates[^"\'\s>]*\.csv', re.I)
MONTH = re.compile(r"^(\d{4})_(\d{2})$")
TYPES = {"national": "nation", "state": "state", "metro": "cbsa", "county": "county"}


class ApartmentListLoader(Loader):
    source_id = "apartment_list"

    def fetch(self) -> list[RawFile]:
        html = self.get(PAGE).text
        links = sorted(set(CSV_LINK.findall(html)))
        rent = [u for u in links if "vacancy" not in u.lower() and "time_on_market" not in u.lower()]
        if not rent:
            raise RuntimeError("Apartment List rent CSV link not found on the data page")
        url = rent[-1]
        return [RawFile(dataset="rent-estimates", data=self.get(url).content, ext="csv", url=url)]

    def parse(self, raw: RawFile) -> Parsed:
        df = pd.read_csv(io.BytesIO(raw.data), dtype={"location_fips_code": str, "FIPS_Code": str})
        df.columns = [c.strip() for c in df.columns]
        low = {c.lower(): c for c in df.columns}
        type_col = low.get("location_type")
        fips_col = low.get("location_fips_code") or low.get("fips_code")
        bed_col = low.get("bed_size") or low.get("bedroom_size")
        if bed_col:
            df = df[df[bed_col].astype(str).str.lower().str.strip("_").isin(["overall", "all"])]
        df["level"] = df[type_col].astype(str).str.lower().map(TYPES)
        df = df[df["level"].notna()].copy()
        code = df[fips_col].astype(str).str.replace(r"\.0$", "", regex=True)
        df["geo_id"] = [
            "nation:US" if lv == "nation" else
            f"state:{c.zfill(2)}" if lv == "state" else
            f"cbsa:{c.zfill(5)}" if lv == "cbsa" else f"county:{c.zfill(5)}"
            for lv, c in zip(df["level"], code)]
        months = [c for c in df.columns if MONTH.match(c)]
        long = df.melt(id_vars=["geo_id"], value_vars=months, var_name="m", value_name="value").dropna(subset=["value"])
        long["period"] = long["m"].map(lambda s: date(int(s[:4]), int(s[5:]), 1))
        obs = long.assign(metric_id="apt_list_rent", moe=None)[["metric_id", "geo_id", "period", "value", "moe"]]
        obs = self.keep_declared_levels(obs.drop_duplicates(["metric_id", "geo_id", "period"]).reset_index(drop=True))
        return Parsed(obs=obs, geos=empty_geos(),
                      expectations=Expectations(min_rows=1000, min_places={"state": 40, "cbsa": 80}))
