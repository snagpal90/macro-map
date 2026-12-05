"""BLS Current Employment Statistics (state and metro, "SAE"): monthly payroll jobs, seasonally adjusted.

The fastest local jobs signal: metro numbers come out about 4-5 weeks after the month ends (QCEW, which counts every
job, lags 5-6 months). Values are revised each month and re-benchmarked every March.
Series ids: SMS + state FIPS + area (5) + industry 00000000 (total nonfarm) + data type 01 (all employees, thousands).
Metros are tried under every state they touch, since BLS files interstate metros under one or more states.
"""
from __future__ import annotations

import json
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos
from .bls_laus import API, BATCH, STATES, QuotaReached

METRIC = "ces_payroll_jobs"
FIRST_YEAR = 2015
NATION = "CES0000000001"
PROBE = "SMS48124200000000001"   # Austin metro, total nonfarm


def sid(state: str, area: str) -> str:
    return f"SMS{state}{area}0000000001"


def sid_to_geo(s: str) -> str:
    if s == NATION:
        return "nation:US"
    area = s[5:10]
    return f"state:{s[3:5]}" if area == "00000" else f"cbsa:{area}"


class BlsCesLoader(Loader):
    source_id = "bls_ces"

    def metro_pairs(self) -> list[tuple[str, str]]:
        if not self.ctx:
            return [("48", "12420"), ("36", "35620"), ("34", "35620")]
        with self.ctx.conn.cursor() as cur:
            cur.execute("""select distinct substr(from_geo, 8, 2), substr(to_geo, 6, 5)
                           from core.geo_crosswalk
                           where method = 'membership' and from_geo like 'county:%%' and to_geo like 'cbsa:%%' order by 2, 1""")
            return [(s, c) for s, c in cur.fetchall()]

    def _post(self, ids: list[str], start: int, end: int) -> tuple[dict, bytes]:
        body = {"seriesid": ids, "startyear": str(start), "endyear": str(end), "registrationkey": self.api_key}
        r = self.http.post(API, json=body, timeout=120)
        r.raise_for_status()
        payload = r.json()
        if payload.get("status") != "REQUEST_SUCCEEDED":
            msg = " ".join(payload.get("message") or [])
            if "threshold" in msg.lower():
                raise QuotaReached(msg)
            # "series does not exist" for some ids is a partial success; anything else is an error
            if payload.get("status") != "REQUEST_NOT_PROCESSED" and payload.get("Results"):
                return payload, r.content
            raise RuntimeError(f"BLS API: {payload.get('status')} {msg}")
        return payload, r.content

    def fetch(self) -> list[RawFile]:
        if not self.api_key:
            raise RuntimeError("BLS_API_KEY is not set")
        end = date.today().year
        have = self.ctx.existing_periods([METRIC]) if self.ctx else set()
        try:
            probe, _ = self._post([PROBE], end - 1, end)
            newest = max((date(int(d["year"]), int(d["period"][1:]), 1)
                          for s in probe["Results"]["series"] for d in s.get("data", [])
                          if d["period"].startswith("M") and d["period"] != "M13"), default=None)
            if newest is not None and newest in have:
                print(f"  bls_ces: newest month {newest} already loaded; nothing new")
                return []
            # full history on the first load; afterwards three years catch new months, revisions and the benchmark
            windows = [(FIRST_YEAR, end)] if len(have) < 24 else [(end - 2, end)]
            ids = [NATION] + [sid(s, "00000") for s in STATES] + [sid(s, c) for s, c in self.metro_pairs()]
            ids = list(dict.fromkeys(ids))
            out = []
            for start, stop in windows:
                for i in range(0, len(ids), BATCH):
                    _, content = self._post(ids[i:i + BATCH], start, stop)
                    out.append(RawFile(dataset=f"{start}-{i // BATCH:03d}", data=content, ext="json", url=API))
            return out
        except QuotaReached as e:
            print(f"::warning::BLS daily request limit reached; payroll jobs skipped until tomorrow ({e})")
            return []

    def parse(self, raw: RawFile) -> Parsed:
        payload = json.loads(raw.data)
        rows = []
        for s in (payload.get("Results") or {}).get("series", []):
            geo = sid_to_geo(s["seriesID"])
            for d in s.get("data", []):
                p = d["period"]
                if not p.startswith("M") or p == "M13" or d["value"] in ("-", ""):
                    continue
                try:
                    v = float(d["value"]) * 1000   # thousands of jobs -> jobs
                except ValueError:
                    continue
                rows.append((METRIC, geo, date(int(d["year"]), int(p[1:]), 1), v))
        obs = pd.DataFrame(rows, columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
        # an interstate metro filed under two states shows up twice with the same numbers: keep one
        obs = obs.drop_duplicates(["metric_id", "geo_id", "period"])
        if self.ctx and len(obs):
            known = {f"cbsa:{c}" for c in self.ctx.geo_codes("cbsa")}
            obs = obs[~obs["geo_id"].str.startswith("cbsa:") | obs["geo_id"].isin(known)]
        obs = self.keep_declared_levels(obs.reset_index(drop=True)) if len(obs) else obs
        return Parsed(obs=obs, geos=empty_geos(),
                      expectations=Expectations(min_rows=1, max_null_share=0.05, revision_tolerance=1.0,
                                                max_big_revision_share=1.0))
