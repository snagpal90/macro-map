"""Defense-industrial layer.

1. Defense manufacturing jobs and establishments (BLS QCEW annual averages, private ownership) summed over a
   set of defense-heavy 6-digit NAICS industries. QCEW hides (suppresses) employment where a few firms
   dominate a county, so the jobs sum counts only the industries it discloses there; establishment counts
   are published even when jobs are hidden, so they're the more complete county signal.

2. Department of Defense contract dollars by place of performance (where the work is done, not where the
   contractor is headquartered), from the USAspending API, by fiscal year. Prime contracts, plus first-tier
   subcontracts as a supply-chain proxy (subcontract reporting is thinner and starts around FY2011).
"""
from __future__ import annotations

import io
import json
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

# ---------------------------------------------------------------- QCEW defense industries
QCEW_URL = "https://data.bls.gov/cew/data/api/{y}/a/industry/{code}.csv"
FIRST_YEAR = 2014
# Defense-heavy NAICS codes. Aerospace (3364xx) also includes civil aviation, so read this as
# "defense and aerospace manufacturing".
DEFENSE_NAICS = {
    "336411": "Aircraft",
    "336412": "Aircraft engines and engine parts",
    "336413": "Other aircraft parts and equipment",
    "336414": "Guided missiles and space vehicles",
    "336415": "Missile and space vehicle propulsion",
    "336419": "Other missile and space vehicle parts",
    "336992": "Military armored vehicles and tanks",
    "336611": "Ship building and repairing",
    "332992": "Small arms ammunition",
    "332993": "Ammunition (except small arms)",
    "332994": "Small arms and ordnance",
    "334511": "Search, detection, navigation and guidance instruments",
}
# agglvl codes for 6-digit NAICS by ownership sector
AGG6 = {"18": "nation", "58": "state", "48": "cbsa", "78": "county"}


def qcew_geo(area: str, level: str) -> str | None:
    if level == "nation":
        return "nation:US"
    if level == "state":
        return f"state:{area[:2]}"
    if level == "county":
        return f"county:{area}" if area.isdigit() and not area.endswith("999") else None
    if level == "cbsa":
        return f"cbsa:{area[1:]}0" if area.startswith("C") and area[1:].isdigit() else None
    return None


class DefenseJobsLoader(Loader):
    source_id = "bls_qcew_defense"

    def wanted_years(self, today: date | None = None) -> list[int]:
        today = today or date.today()
        years = list(range(FIRST_YEAR, today.year))
        if not self.ctx:
            return years[-2:]
        have = {p.year for p in self.ctx.existing_periods(list(self.metrics))}
        recent = set(years[-2:])   # annual averages are revised once
        return [y for y in years if y in recent or y not in have]

    def fetch(self) -> list[RawFile]:
        out = []
        for y in self.wanted_years():
            parts = []
            for code in DEFENSE_NAICS:
                url = QCEW_URL.format(y=y, code=code)
                r = self.http.get(url, timeout=180)
                if r.status_code == 404 or len(r.content) < 200:
                    continue
                r.raise_for_status()
                df = pd.read_csv(io.BytesIO(r.content), dtype=str)
                parts.append(df[(df["own_code"] == "5") & df["agglvl_code"].isin(AGG6)])
            if len(parts) < len(DEFENSE_NAICS) // 2:
                continue   # year not published yet
            buf = io.StringIO()
            pd.concat(parts, ignore_index=True).to_csv(buf, index=False)
            out.append(RawFile(dataset=str(y), data=buf.getvalue().encode(), ext="csv",
                               url=QCEW_URL.format(y=y, code="{naics}")))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        df = pd.read_csv(io.BytesIO(raw.data), dtype=str)
        df = df[(df["own_code"] == "5") & df["agglvl_code"].isin(AGG6) & df["industry_code"].isin(DEFENSE_NAICS)].copy()
        df["level"] = df["agglvl_code"].map(AGG6)
        df["geo_id"] = [qcew_geo(a, lv) for a, lv in zip(df["area_fips"], df["level"])]
        df = df[df["geo_id"].notna()]
        hidden = df["disclosure_code"].fillna("").str.strip().eq("N")
        df["emp"] = pd.to_numeric(df["annual_avg_emplvl"], errors="coerce").where(~hidden)
        df["estabs"] = pd.to_numeric(df["annual_avg_estabs"], errors="coerce")
        g = df.groupby("geo_id").agg(emp=("emp", "sum"), emp_n=("emp", "count"), estabs=("estabs", "sum"))
        period = date(int(raw.dataset), 1, 1)
        frames = []
        if "defense_mfg_jobs" in self.metrics:
            e = g[g["emp_n"] > 0]   # at least one industry disclosed
            frames.append(pd.DataFrame({"metric_id": "defense_mfg_jobs", "geo_id": e.index, "period": period,
                                        "value": e["emp"].values, "moe": None}))
        if "defense_mfg_estabs" in self.metrics:
            frames.append(pd.DataFrame({"metric_id": "defense_mfg_estabs", "geo_id": g.index, "period": period,
                                        "value": g["estabs"].values, "moe": None}))
        obs = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        obs = self.keep_declared_levels(obs) if len(obs) else obs
        return Parsed(obs=obs, geos=empty_geos(),
                      expectations=Expectations(min_rows=500, min_places={"state": 45, "county": 300},
                                                max_null_share=0.0))


# ---------------------------------------------------------------- USAspending DoD contracts
USA_URL = "https://api.usaspending.gov/api/v2/search/spending_by_geography/"
FIRST_FY = 2010
CONTRACT_TYPES = ["A", "B", "C", "D"]   # definitive contracts, purchase orders, delivery orders, BPA calls
STATE_FIPS = {
    "AL": "01", "AK": "02", "AZ": "04", "AR": "05", "CA": "06", "CO": "08", "CT": "09", "DE": "10", "DC": "11",
    "FL": "12", "GA": "13", "HI": "15", "ID": "16", "IL": "17", "IN": "18", "IA": "19", "KS": "20", "KY": "21",
    "LA": "22", "ME": "23", "MD": "24", "MA": "25", "MI": "26", "MN": "27", "MS": "28", "MO": "29", "MT": "30",
    "NE": "31", "NV": "32", "NH": "33", "NJ": "34", "NM": "35", "NY": "36", "NC": "37", "ND": "38", "OH": "39",
    "OK": "40", "OR": "41", "PA": "42", "RI": "44", "SC": "45", "SD": "46", "TN": "47", "TX": "48", "UT": "49",
    "VT": "50", "VA": "51", "WA": "53", "WV": "54", "WI": "55", "WY": "56", "PR": "72",
}
# metric -> subawards flag
USA_METRICS = {"dod_contracts": False, "dod_subcontracts": True}


def current_fy(today: date | None = None) -> int:
    today = today or date.today()
    return today.year + 1 if today.month >= 10 else today.year


def fy_period(fy: int) -> date:
    """Fiscal year FY runs Oct (FY-1) to Sep FY; stored as Jan 1 of FY so it lines up with annual layers."""
    return date(fy, 1, 1)


class DodContractsLoader(Loader):
    source_id = "usaspending"

    def wanted_fys(self, today: date | None = None) -> list[int]:
        cur = current_fy(today)
        fys = list(range(FIRST_FY, cur))   # completed fiscal years only
        if not self.ctx:
            return fys[-1:]
        have = {p.year for p in self.ctx.existing_periods(list(self.metrics))}
        recent = set(fys[-2:])   # late-reported actions keep landing for a while
        return [f for f in fys if f in recent or f not in have]

    def _post(self, body: dict) -> list[dict]:
        r = self.http.post(USA_URL, json=body, timeout=300)
        r.raise_for_status()
        return r.json().get("results", [])

    def fetch(self) -> list[RawFile]:
        out = []
        for mid, sub in USA_METRICS.items():
            if mid not in self.metrics:
                continue
            for fy in self.wanted_fys():
                payload = {}
                for layer in ("state", "county"):
                    body = {"scope": "place_of_performance", "geo_layer": layer, "subawards": sub,
                            "filters": {"agencies": [{"type": "awarding", "tier": "toptier",
                                                      "name": "Department of Defense"}],
                                        "award_type_codes": CONTRACT_TYPES,
                                        "time_period": [{"start_date": f"{fy - 1}-10-01", "end_date": f"{fy}-09-30"}]}}
                    payload[layer] = self._post(body)
                if len(payload["county"]) < 100:
                    continue   # not reported yet (subcontracts lag a year or more)
                out.append(RawFile(dataset=f"{mid}-fy{fy}", data=json.dumps(payload).encode(), ext="json", url=USA_URL))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        mid, fy = raw.dataset.rsplit("-fy", 1)
        payload = json.loads(raw.data)
        rows = []
        for r in payload.get("state", []):
            fips = STATE_FIPS.get(str(r.get("shape_code", "")).upper())
            if fips:
                rows.append((f"state:{fips}", r.get("aggregated_amount")))
        for r in payload.get("county", []):
            code = str(r.get("shape_code") or "")
            if len(code) == 5 and code.isdigit() and not code.endswith("000"):
                rows.append((f"county:{code}", r.get("aggregated_amount")))
        df = pd.DataFrame(rows, columns=["geo_id", "value"])
        df["value"] = pd.to_numeric(df["value"], errors="coerce")
        df = df.dropna().groupby("geo_id", as_index=False)["value"].sum()
        obs = df.assign(metric_id=mid, period=fy_period(int(fy)), moe=None)[["metric_id", "geo_id", "period", "value", "moe"]]
        obs = self.keep_declared_levels(obs)
        need = {"state": 45, "county": 1000} if mid == "dod_contracts" else {"state": 30}
        return Parsed(obs=obs, geos=empty_geos(),
                      expectations=Expectations(min_rows=50, min_places=need, max_null_share=0.0,
                                                revision_tolerance=0.25, max_big_revision_share=0.5))
