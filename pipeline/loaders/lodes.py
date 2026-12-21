"""Census LEHD LODES: jobs by where people work, summed from census blocks to tracts and counties.

  lodes_jobs         all jobs located in the place (workplace area characteristics, all job types, JT00)
  lodes_office_jobs  jobs in office-using sectors: information, finance and insurance, real estate, professional
                     and technical services, and management of companies (NAICS 51, 52, 53, 54, 55)

LODES8 uses 2020 census blocks, so its tracts line up with the ACS tracts the map draws. Each state posts one
gzipped CSV per year (ga_wac_S000_JT00_2024.csv.gz). States finish on different schedules, so a year loads once
most states have it. A state that hasn't posted the newest year yet gets its latest earlier year as a stand-in
(the deal sheet uses each tract's latest value), and its newest year loads on its own once posted.

Connecticut: LODES8 still codes Connecticut tracts under the eight old counties (09001...), while the map uses
the nine planning regions adopted in 2022 (09110...). The six-digit tract number was kept, so tracts are matched
on it within the state.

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
FIPS = {"al": "01", "ak": "02", "az": "04", "ar": "05", "ca": "06", "co": "08", "ct": "09", "de": "10", "dc": "11",
        "fl": "12", "ga": "13", "hi": "15", "id": "16", "il": "17", "in": "18", "ia": "19", "ks": "20", "ky": "21",
        "la": "22", "me": "23", "md": "24", "ma": "25", "mi": "26", "mn": "27", "ms": "28", "mo": "29", "mt": "30",
        "ne": "31", "nv": "32", "nh": "33", "nj": "34", "nm": "35", "ny": "36", "nc": "37", "nd": "38", "oh": "39",
        "ok": "40", "or": "41", "pa": "42", "ri": "44", "sc": "45", "sd": "46", "tn": "47", "tx": "48", "ut": "49",
        "vt": "50", "va": "51", "wa": "53", "wv": "54", "wi": "55", "wy": "56"}
MIN_STATES = 45          # a year loads once this many states have posted it
GROWTH_GAP = 5           # also load the year this many years before the newest, for 5-year job growth in the rings
FILL_BACK = 3            # a state missing the newest year falls back up to this many years


def ct_remap(tracts: pd.Series, known: list[str]) -> pd.Series:
    """Old Connecticut tract codes (county-based) -> planning-region codes, matched on the six-digit tract number.
    Codes outside Connecticut, already current, or without a unique match are returned unchanged."""
    by_num: dict[str, list[str]] = {}
    for k in known:
        if k.startswith("09"):
            by_num.setdefault(k[5:], []).append(k)
    known_set = set(known)

    def fix(t: str) -> str:
        if not t.startswith("09") or t in known_set:
            return t
        m = by_num.get(t[5:], [])
        return m[0] if len(m) == 1 else t
    return tracts.map(fix)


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

    def _states_loaded(self, y: int) -> set[str]:
        """Two-digit state codes that already have tract jobs for year y."""
        if not self.ctx:
            return set()
        with self.ctx.conn.cursor() as cur:
            cur.execute("""select distinct substr(g.code, 1, 2) from core.observation o
                           join core.metric m using (metric_key) join core.geography g using (geo_key)
                           where m.metric_id = 'lodes_jobs' and g.level = 'tract' and o.period = %s""", (date(y, 1, 1),))
            return {r[0] for r in cur.fetchall()}

    def _get(self, st: str, y: int) -> bytes | None:
        r = self.http.get(BASE.format(st=st, y=y), timeout=300)
        return r.content if r.status_code == 200 else None

    def _raw(self, dataset: str, table: pd.DataFrame, st: str, y: int) -> RawFile:
        buf = io.StringIO()
        table.to_csv(buf, index=False)
        # the archived file is the tract roll-up of the state block files, which are public at BASE
        return RawFile(dataset=dataset, data=buf.getvalue().encode(), ext="csv", url=BASE.format(st=st, y=y))

    def fetch(self) -> list[RawFile]:
        newest = self.newest_year()
        if newest is None:
            print("::warning::LODES: no recent year found on lehd.ces.census.gov")
            return []
        have = {p.year for p in self.ctx.existing_periods(list(self.metrics))} if self.ctx else set()
        out = []
        self.missing: dict[int, list[str]] = {}
        for y in (newest, newest - GROWTH_GAP):
            if y not in have:
                parts, missing = {}, []
                for st in STATES:
                    data = self._get(st, y)
                    if data is None:
                        missing.append(st)
                    else:
                        parts[st] = tract_totals(data)
                if len(parts) < MIN_STATES:
                    print(f"::warning::LODES {y}: only {len(parts)} states posted; waiting")
                    continue
                out.append(self._raw(f"wac-{y}", pd.concat(parts.values(), ignore_index=True), "{st}", y))
            else:
                # year already loaded: pick up states that were missing (posted late, or dropped as unknown places)
                loaded = self._states_loaded(y)
                missing = []
                for st in STATES:
                    if FIPS[st] in loaded:
                        continue
                    data = self._get(st, y)
                    if data is None:
                        missing.append(st)
                    else:
                        out.append(self._raw(f"wac-{y}-{st}", tract_totals(data), st, y))
            self.missing[y] = missing
            if y != newest:
                continue
            # states still without the newest year: use their latest earlier year as a stand-in
            for st in missing:
                for yy in range(y - 1, y - 1 - FILL_BACK, -1):
                    if FIPS[st] in self._states_loaded(yy) and yy in have:
                        break
                    data = self._get(st, yy)
                    if data is not None:
                        out.append(self._raw(f"wac-{yy}-{st}", tract_totals(data), st, yy))
                        print(f"LODES: {st} has no {y} file yet; using {yy}")
                        break
        return out

    def parse(self, raw: RawFile) -> Parsed:
        bits = raw.dataset.split("-")          # wac-2024 (all states) or wac-2023-ak (one state)
        y, one_state = int(bits[1]), (bits[2] if len(bits) > 2 else None)
        period = date(y, 1, 1)
        t = pd.read_csv(io.BytesIO(raw.data), dtype={"tract": str})
        t["tract"] = t["tract"].str.zfill(11)
        if self.ctx and t["tract"].str.startswith("09").any():
            t["tract"] = ct_remap(t["tract"], [c for c in self.ctx.geo_codes("tract", with_shape_only=False) if c.startswith("09")])
            t = t.groupby("tract", as_index=False)[["C000", "office"]].sum()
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
        exp = (Expectations(min_rows=100, min_places={"tract": 50}, max_null_share=0.0) if one_state else
               Expectations(min_rows=100000, min_places={"tract": 60000, "county": 2900}, max_null_share=0.0))
        p = Parsed(obs=obs, geos=empty_geos(), expectations=exp)
        p.notes = {"year": y, "state": one_state, "tracts": int(t["tract"].nunique()),
                   "missing_states": [] if one_state else getattr(self, "missing", {}).get(y, [])}
        return p
