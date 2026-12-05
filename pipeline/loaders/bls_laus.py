"""BLS LAUS: monthly unemployment rate for states and counties, via the BLS API v2 (50 series per call)."""
from __future__ import annotations

import json
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

API = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
BATCH = 50
YEARS_BACK = 10
STATES = ["01", "02", "04", "05", "06", "08", "09", "10", "11", "12", "13", "15", "16", "17", "18", "19", "20", "21",
          "22", "23", "24", "25", "26", "27", "28", "29", "30", "31", "32", "33", "34", "35", "36", "37", "38", "39",
          "40", "41", "42", "44", "45", "46", "47", "48", "49", "50", "51", "53", "54", "55", "56", "72"]
MEASURE = {"laus_unemployment_rate": "03"}


def series_id(level: str, code: str, measure: str) -> str:
    if level == "state":
        return f"LAUST{code}00000000000{measure}"
    return f"LAUCN{code}00000000{measure}"


def series_to_geo(sid: str) -> tuple[str, str]:
    measure = sid[-2:]
    if sid.startswith("LAUST"):
        return f"state:{sid[5:7]}", measure
    return f"county:{sid[5:10]}", measure


class BlsLausLoader(Loader):
    source_id = "bls_laus"

    def all_series(self) -> list[str]:
        counties = self.ctx.geo_codes("county") if self.ctx else ["36061", "06037"]
        ids = []
        for mid, meas in MEASURE.items():
            if mid not in self.metrics:
                continue
            ids += [series_id("state", s, meas) for s in STATES]
            ids += [series_id("county", c, meas) for c in counties]
        return ids

    def fetch(self) -> list[RawFile]:
        if not self.api_key:
            raise RuntimeError("BLS_API_KEY is not set")
        ids = self.all_series()
        end = date.today().year
        out = []
        for i in range(0, len(ids), BATCH):
            body = {"seriesid": ids[i:i + BATCH], "startyear": str(end - YEARS_BACK + 1), "endyear": str(end),
                    "registrationkey": self.api_key}
            r = self.http.post(API, json=body, timeout=120)
            r.raise_for_status()
            payload = r.json()
            if payload.get("status") != "REQUEST_SUCCEEDED":
                raise RuntimeError(f"BLS API: {payload.get('status')} {payload.get('message')}")
            out.append(RawFile(dataset=f"batch-{i // BATCH:03d}", data=r.content, ext="json", url=API))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        payload = json.loads(raw.data)
        by_measure = {v: k for k, v in MEASURE.items()}
        rows = []
        for s in payload["Results"]["series"]:
            geo, meas = series_to_geo(s["seriesID"])
            mid = by_measure.get(meas)
            for d in s.get("data", []):
                p = d["period"]
                if not p.startswith("M") or p == "M13" or d["value"] in ("-", ""):
                    continue
                rows.append((mid, geo, date(int(d["year"]), int(p[1:]), 1), float(d["value"])))
        obs = pd.DataFrame(rows, columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
        return Parsed(obs=obs, geos=empty_geos(), expectations=Expectations(min_rows=1, max_null_share=0.05))
