"""Zillow Research: ZORI (asking rent, all homes + multifamily) and ZHVI (typical home value, mid tier).

Monthly CSVs, one row per region and one column per month. Counties map by FIPS; metros map to CBSA codes by
matching Zillow's 'City, ST' to the first principal city and state in the CBSA title; states map by name.
ZIP-level files are left for phase 3 (needs ZIP/ZCTA boundaries).
"""
from __future__ import annotations

import io
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

BASE = "https://files.zillowstatic.com/research/public_csvs/"
FILES = {
    "zori": {"cbsa": "zori/Metro_zori_uc_sfrcondomfr_sm_month.csv",
             "county": "zori/County_zori_uc_sfrcondomfr_sm_month.csv"},
    "zori_mf": {"cbsa": "zori/Metro_zori_uc_mfr_sm_month.csv"},
    "zhvi": {"cbsa": "zhvi/Metro_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv",
             "county": "zhvi/County_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv",
             "state": "zhvi/State_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv"},
}
STATE_FIPS = {
    "Alabama": "01", "Alaska": "02", "Arizona": "04", "Arkansas": "05", "California": "06", "Colorado": "08",
    "Connecticut": "09", "Delaware": "10", "District of Columbia": "11", "Florida": "12", "Georgia": "13",
    "Hawaii": "15", "Idaho": "16", "Illinois": "17", "Indiana": "18", "Iowa": "19", "Kansas": "20",
    "Kentucky": "21", "Louisiana": "22", "Maine": "23", "Maryland": "24", "Massachusetts": "25", "Michigan": "26",
    "Minnesota": "27", "Mississippi": "28", "Missouri": "29", "Montana": "30", "Nebraska": "31", "Nevada": "32",
    "New Hampshire": "33", "New Jersey": "34", "New Mexico": "35", "New York": "36", "North Carolina": "37",
    "North Dakota": "38", "Ohio": "39", "Oklahoma": "40", "Oregon": "41", "Pennsylvania": "42",
    "Rhode Island": "44", "South Carolina": "45", "South Dakota": "46", "Tennessee": "47", "Texas": "48",
    "Utah": "49", "Vermont": "50", "Virginia": "51", "Washington": "53", "West Virginia": "54",
    "Wisconsin": "55", "Wyoming": "56",
}
DATE_COL = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def metro_key(name: str) -> str:
    """'New York-Newark-Jersey City, NY-NJ' and 'New York, NY' both -> 'new york|ny'."""
    if "," not in name:
        return name.lower().strip()
    city, states = name.rsplit(",", 1)
    first_city = city.split("-")[0].split("/")[0].strip().lower()
    first_state = states.strip().split("-")[0].split(" ")[0].lower()
    return f"{first_city}|{first_state}"


class ZillowLoader(Loader):
    source_id = "zillow"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._cbsa_by_key: dict[str, str] | None = None

    def cbsa_lookup(self) -> dict[str, str]:
        if self._cbsa_by_key is None:
            self._cbsa_by_key = {}
            if self.ctx:
                with self.ctx.conn.cursor() as cur:
                    cur.execute("select code, name from core.geography where level='cbsa' and boundary_vintage is not null")
                    for code, name in cur.fetchall():
                        self._cbsa_by_key.setdefault(metro_key(name), code)
        return self._cbsa_by_key

    def fetch(self) -> list[RawFile]:
        out = []
        for mid, files in FILES.items():
            if mid not in self.metrics:
                continue
            for level, path in files.items():
                if level not in self.metrics[mid].levels:
                    continue
                r = self.get(BASE + path)
                out.append(RawFile(dataset=f"{mid}-{level}", data=r.content, ext="csv", url=BASE + path))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        mid, level = raw.dataset.rsplit("-", 1)
        df = pd.read_csv(io.BytesIO(raw.data), dtype={"StateCodeFIPS": str, "MunicipalCodeFIPS": str})
        if level == "county":
            df["geo_id"] = "county:" + df["StateCodeFIPS"].str.zfill(2) + df["MunicipalCodeFIPS"].str.zfill(3)
        elif level == "state":
            df["geo_id"] = df["RegionName"].map(lambda n: f"state:{STATE_FIPS[n]}" if n in STATE_FIPS else None)
        else:
            look = self.cbsa_lookup()
            df["geo_id"] = df.apply(
                lambda r: "nation:US" if r.get("RegionType") == "country"
                else (f"cbsa:{look[metro_key(r['RegionName'])]}" if metro_key(r["RegionName"]) in look else None), axis=1)
        unmatched = df["geo_id"].isna().sum()
        df = df[df["geo_id"].notna()]
        dates = [c for c in df.columns if DATE_COL.match(c)]
        long = df.melt(id_vars=["geo_id"], value_vars=dates, var_name="d", value_name="value").dropna(subset=["value"])
        long["period"] = long["d"].map(lambda s: date(int(s[:4]), int(s[5:7]), 1))
        long["metric_id"] = mid
        long["moe"] = None
        obs = long[["metric_id", "geo_id", "period", "value", "moe"]].drop_duplicates(["metric_id", "geo_id", "period"])
        obs = self.keep_declared_levels(obs.reset_index(drop=True)) if len(obs) else obs
        need = {"county": {"county": 2000 if mid == "zhvi" else 300}, "state": {"state": 50},
                "cbsa": {"cbsa": 600 if mid == "zhvi" else 100 if mid == "zori_mf" else 150}}[level]
        p = Parsed(obs=obs, geos=empty_geos(), expectations=Expectations(min_rows=100, min_places=need, max_null_share=0.01))
        p.notes = {"unmatched_regions": int(unmatched)}
        return p
