"""FRED: national context series (rates, CPI). One API call per series."""
from __future__ import annotations

import json

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

API = "https://api.stlouisfed.org/fred/series/observations"
NATION = pd.DataFrame([{"geo_id": "nation:US", "level": "nation", "code": "US",
                        "name": "United States", "state_fips": None}])


class FredLoader(Loader):
    source_id = "fred"

    def fetch(self) -> list[RawFile]:
        if not self.api_key:
            raise RuntimeError("FRED_API_KEY is not set")
        files = []
        for m in self.metrics.values():
            sid = m.config["series_id"]
            r = self.get(API, series_id=sid, api_key=self.api_key, file_type="json")
            files.append(RawFile(dataset=sid, data=r.content, ext="json", url=f"{API}?series_id={sid}"))
        return files

    def parse(self, raw: RawFile) -> Parsed:
        payload = json.loads(raw.data)
        metric_id = next(k for k, m in self.metrics.items() if m.config["series_id"] == raw.dataset)
        rows = [(o["date"], o["value"]) for o in payload.get("observations", []) if o["value"] not in (".", "")]
        obs = pd.DataFrame(rows, columns=["period", "value"])
        obs["period"] = pd.to_datetime(obs["period"]).dt.date
        obs["value"] = obs["value"].astype(float)
        obs["metric_id"] = metric_id
        obs["geo_id"] = "nation:US"
        obs["moe"] = None
        return Parsed(
            obs=obs[["metric_id", "geo_id", "period", "value", "moe"]],
            geos=NATION.copy() if len(obs) else empty_geos(),
            expectations=Expectations(min_rows=12, min_places={"nation": 1}),
        )
