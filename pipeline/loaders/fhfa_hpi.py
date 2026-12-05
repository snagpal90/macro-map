"""FHFA House Price Index.

- Annual developmental all-transactions index for states, metros (CBSAs) and counties (xlsx files).
- Quarterly all-transactions index for metros (csv).
Tract and ZIP indexes exist too; they wait for phase 3 because of database size.
"""
from __future__ import annotations

import io
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

ANNUAL = "https://www.fhfa.gov/hpi/download/annual/hpi_at_{lvl}.xlsx"
ANNUAL_LEVELS = {"state": "state", "cbsa": "cbsa", "county": "county"}
QUARTERLY_METRO = "https://www.fhfa.gov/hpi/download/quarterly_datasets/hpi_at_metro.csv"


def _find_header(df: pd.DataFrame) -> int:
    for i in range(min(len(df), 30)):
        cells = [str(c).strip().lower() for c in df.iloc[i].tolist()]
        if "year" in cells and "hpi" in cells:
            return i
    raise ValueError("FHFA file: header row with 'Year' and 'HPI' not found")


def _code_column(cols: list[str], level: str) -> str:
    want = {"state": ["fips code", "fips", "state fips"], "county": ["fips code", "fips"],
            "cbsa": ["cbsa", "cbsa code"]}[level]
    low = {c.lower(): c for c in cols}
    for w in want:
        if w in low:
            return low[w]
    for c in cols:
        if any(w in c.lower() for w in want):
            return c
    raise ValueError(f"FHFA {level} file: code column not found in {cols}")


class FhfaHpiLoader(Loader):
    source_id = "fhfa_hpi"

    def fetch(self) -> list[RawFile]:
        out = []
        if "fhfa_hpi_annual" in self.metrics:
            for level, name in ANNUAL_LEVELS.items():
                url = ANNUAL.format(lvl=name)
                out.append(RawFile(dataset=f"annual-{level}", data=self.get(url).content, ext="xlsx", url=url))
        if "fhfa_hpi_quarterly" in self.metrics:
            out.append(RawFile(dataset="quarterly-cbsa", data=self.get(QUARTERLY_METRO).content, ext="csv",
                               url=QUARTERLY_METRO))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        kind, level = raw.dataset.split("-")
        if kind == "annual":
            obs = self._annual(raw.data, level)
            need = {"state": {"state": 50}, "cbsa": {"cbsa": 380}, "county": {"county": 1000}}[level]
        else:
            obs = self._quarterly(raw.data)
            need = {"cbsa": 350}   # ~410 rows include metro divisions, which are not CBSAs
        obs = self.keep_declared_levels(obs) if len(obs) else obs
        return Parsed(obs=obs, geos=empty_geos(),
                      expectations=Expectations(min_rows=100, min_places=need, max_null_share=0.25))

    def _annual(self, data: bytes, level: str) -> pd.DataFrame:
        raw = pd.read_excel(io.BytesIO(data), header=None, dtype=str)
        h = _find_header(raw)
        df = raw.iloc[h + 1:].copy()
        df.columns = [str(c).strip() for c in raw.iloc[h].tolist()]
        code_col = _code_column(list(df.columns), level)
        year_col = next(c for c in df.columns if c.lower() == "year")
        hpi_col = next(c for c in df.columns if c.lower() == "hpi")
        df = df[df[year_col].fillna("").str.strip().str.fullmatch(r"\d{4}")]
        code = df[code_col].str.strip()
        if level == "state":
            gid = "state:" + code.str.zfill(2).str[:2]
        elif level == "county":
            gid = "county:" + code.str.zfill(5)
        else:
            gid = "cbsa:" + code.str.zfill(5)
        return pd.DataFrame({
            "metric_id": "fhfa_hpi_annual", "geo_id": gid.values,
            "period": [date(int(y), 1, 1) for y in df[year_col]],
            "value": pd.to_numeric(df[hpi_col].str.strip(), errors="coerce").values, "moe": None,
        }).drop_duplicates(["metric_id", "geo_id", "period"])

    def _quarterly(self, data: bytes) -> pd.DataFrame:
        df = pd.read_csv(io.BytesIO(data), header=None, dtype=str)
        # columns: name, cbsa code, year, quarter, index, [standard error]
        df = df[df[2].fillna("").str.strip().str.fullmatch(r"\d{4}")]
        return pd.DataFrame({
            "metric_id": "fhfa_hpi_quarterly", "geo_id": ("cbsa:" + df[1].str.strip().str.zfill(5)).values,
            "period": [date(int(y), 3 * (int(q) - 1) + 1, 1) for y, q in zip(df[2], df[3])],
            "value": pd.to_numeric(df[4].str.strip(), errors="coerce").values, "moe": None,
        }).drop_duplicates(["metric_id", "geo_id", "period"])
