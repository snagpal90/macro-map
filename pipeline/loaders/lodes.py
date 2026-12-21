"""Census LEHD LODES: jobs by where people work, summed from census blocks to tracts and counties.

  lodes_jobs         all jobs located in the place (workplace area characteristics, all job types, JT00)
  lodes_office_jobs  jobs in office-using sectors: information, finance and insurance, real estate, professional
                     and technical services, and management of companies (NAICS 51, 52, 53, 54, 55)

LODES8 uses 2020 census blocks, so its tracts line up with the ACS tracts the map draws. Each state posts one
gzipped CSV per year (ga_wac_S000_JT00_2024.csv.gz). States finish on different schedules, so a year loads once
most states have it; states still missing are listed in the release notes and fill in on a later run.

The deal sheet sums these over every tract within 3, 5 and 10 miles of an address.
"""
from __future__ import annotations

import gzip
import io
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

BASE = "https://lehd.ces.census.gov/data/lodes/LODES8/{st}/wac/{st}_wac_S000_JT00_{y}.csv.gz"
# 50 states + DC (LODES has no Puerto Rico)
STATES = ["al", "ak", "az", "ar", "ca", "co", "ct", "de", "dc", "fl", "ga", "hi", "id", "il", "in", "ia", "ks", "ky",
          "la", "me", "md", "ma", "mi", "mn", "ms", "mo", "mt", "ne", "nv", "nh", "nj", "nm", "ny", "nc", "nd", "oh",
          "ok", "or", "pa", "ri", "sc", "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv", "wi", "wy"]
OFFICE = ["CNS09", "CNS10", "CNS11", "CNS12", "CNS13"]
MIN_STATES = 45          # a year loads once this many states have posted it
GROWTH_GAP = 5           # also load the year this many years before the newest, for 5-year job growth in the rings


def tract_totals(data: bytes) -> pd.DataFrame:
    """One state's block file -> jobs and office jobs per tract (first 11 digits of the 15-digit block code)."""
    raw = gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data
    df = pd.read_csv(io.BytesIO(raw), usecols=["w_geocode", "C000", *OFFICE], dtype={"w_geocode": str})
    df["tract"] = df["w_geocode"].str.zfill(15).str[:11]
    df["office"] = df[OFFICE].sum(axis=1)
    return df.groupby("tract", as_index=False)[["C000", "office"]].sum()


class LodesLoader(Loader):
    source_id = "lodes"

    def _head(self, url: str) -> bool:
        try:
            r = self.http.head(url, timeout=60, allow_redirects=True)
            return r.status_code == 200 and int(r.headers.get("Content-Length") or 1) > 0
        except Exception:  # noqa: BLE001
            return False

    def newest_year(self, today: date | None = None) -> int | None:
        """Newest year that most states have posted (probing a few large states first keeps this quick)."""
        today = today or date.today()
        for y in range(today.year - 1, today.year - 6, -1):
            probe = ["ca", "tx", "ny", "fl", "il"]
            if sum(self._head(BASE.format(st=s, y=y)) for s in probe) >= 4:
                return y
        return None

    def fetch(self) -> list[RawFile]:
        newest = self.newest_year()
        if newest is None:
            print("::warning::LODES: no recent year found on lehd.ces.census.gov")
            return []
        have = {p.year for p in self.ctx.existing_periods(list(self.metrics))} if self.ctx else set()
        out = []
        self.missing: dict[int, list[str]] = {}
        for y in (newest, newest - GROWTH_GAP):
            if y in have:
                continue
            parts, missing = {}, []
            for st in STATES:
                r = self.http.get(BASE.format(st=st, y=y), timeout=300)
                if r.status_code != 200:
                    missing.append(st)
                    continue
                parts[st] = tract_totals(r.content)
            if len(parts) < MIN_STATES:
                print(f"::warning::LODES {y}: only {len(parts)} states posted; waiting")
                continue
            table = pd.concat(parts.values(), ignore_index=True)
            buf = io.StringIO()
            table.to_csv(buf, index=False)
            self.missing[y] = missing
            # the archived file is the tract roll-up of the state block files, which are public at BASE
            out.append(RawFile(dataset=f"wac-{y}", data=buf.getvalue().encode(), ext="csv", url=BASE.format(st="{st}", y=y)))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        y = int(raw.dataset.split("-")[1])
        period = date(y, 1, 1)
        t = pd.read_csv(io.BytesIO(raw.data), dtype={"tract": str})
        t["tract"] = t["tract"].str.zfill(11)
        t["county"] = t["tract"].str[:5]
        c = t.groupby("county", as_index=False)[["C000", "office"]].sum()
        frames = []
        for mid, col in (("lodes_jobs", "C000"), ("lodes_office_jobs", "office")):
            frames.append(pd.DataFrame({"metric_id": mid, "geo_id": "tract:" + t["tract"], "period": period,
                                        "value": t[col].astype(float), "moe": None}))
            frames.append(pd.DataFrame({"metric_id": mid, "geo_id": "county:" + c["county"], "period": period,
                                        "value": c[col].astype(float), "moe": None}))
        obs = pd.concat(frames, ignore_index=True)
        obs = obs[obs["metric_id"].isin(self.metrics)]
        obs = self.keep_declared_levels(obs.reset_index(drop=True))
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=100000, min_places={"tract": 60000, "county": 2900},
                                             max_null_share=0.0))
        p.notes = {"year": y, "tracts": int(t["tract"].nunique()), "missing_states": getattr(self, "missing", {}).get(y, [])}
        return p
