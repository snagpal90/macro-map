"""Medicare Advantage share by county, from CMS's monthly MA State/County Penetration files (free, no key).

Each month CMS publishes, for every county, Medicare beneficiaries eligible for MA and those enrolled in an MA
plan. We load every January from 2019 and every month of the last two years.

  medicare_eligibles   Medicare beneficiaries eligible for Medicare Advantage
  ma_enrolled          those enrolled in a Medicare Advantage plan
  ma_penetration_pct   enrolled / eligibles, in percent (county from the file; metro, state and US from the
                       summed counts, so they're true shares rather than averages of county shares)
"""
from __future__ import annotations

import calendar
import io
import re
import zipfile
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

PAGE = ("https://www.cms.gov/data-research/statistics-trends-and-reports/medicare-advantagepart-d-contract-and-"
        "enrollment-data/ma-state/county-penetration/ma-state-county-penetration-{y}-{m:02d}")
GUESS = "https://www.cms.gov/files/zip/ma-state-county-penetration-{month}-{y}.zip"
FIRST_YEAR = 2019
RECENT_MONTHS = 24


def months_wanted(today: date) -> list[date]:
    d = date(today.year, today.month, 1)
    recent = []
    for _ in range(RECENT_MONTHS):
        recent.append(d)
        d = date(d.year - (d.month == 1), 12 if d.month == 1 else d.month - 1, 1)
    janns = [date(y, 1, 1) for y in range(FIRST_YEAR, today.year + 1)]
    return sorted(set(recent) | set(janns))


def read_penetration(data: bytes) -> pd.DataFrame:
    """county geo_id, eligibles, enrolled from one month's zip (a CSV inside)."""
    zf = zipfile.ZipFile(io.BytesIO(data))
    name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
    df = pd.read_csv(zf.open(name), dtype=str, encoding="latin-1")
    cols = {re.sub(r"[^a-z]", "", c.lower()): c for c in df.columns}
    if "fips" in cols:
        fips = df[cols["fips"]].astype(str).str.replace(r"\.0$", "", regex=True).str.zfill(5)
    else:
        st = next(cols[k] for k in cols if k in ("fipsst", "fipsstate", "statefips"))
        co = next(cols[k] for k in cols if k in ("fipscnty", "fipscounty", "countyfips"))
        fips = df[st].astype(str).str.zfill(2) + df[co].astype(str).str.zfill(3)
    num = lambda c: pd.to_numeric(df[cols[c]].astype(str).str.replace(",", ""), errors="coerce")  # noqa: E731
    out = pd.DataFrame({"geo_id": "county:" + fips, "eligibles": num("eligibles"), "enrolled": num("enrolled")})
    out = out[out["geo_id"].str.fullmatch(r"county:\d{5}") & out["eligibles"].gt(0)]
    return out.groupby("geo_id", as_index=False).sum()


class CmsMaLoader(Loader):
    source_id = "cms_ma"

    def zip_url(self, d: date) -> str | None:
        try:
            r = self.http.get(PAGE.format(y=d.year, m=d.month), timeout=60)
            if r.ok:
                m = re.search(r'href="([^"]+/files/zip/[^"]+\.zip)"', r.text)
                if m:
                    return m.group(1) if m.group(1).startswith("http") else "https://www.cms.gov" + m.group(1)
        except Exception:  # noqa: BLE001
            pass
        return GUESS.format(month=calendar.month_name[d.month].lower(), y=d.year)

    def fetch(self) -> list[RawFile]:
        have = self.ctx.existing_periods(["ma_enrolled"]) if self.ctx else set()
        out = []
        months = [d for d in months_wanted(date.today()) if d not in have]
        for d in months[-40:]:
            url = self.zip_url(d)
            r = self.http.get(url, timeout=180)
            if not r.ok or r.content[:2] != b"PK":
                continue   # that month isn't posted (yet)
            out.append(RawFile(dataset=d.isoformat()[:7], data=r.content, ext="zip", url=url))
        return out

    def areas(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        with self.ctx.conn.cursor() as cur:
            cur.execute("select from_geo, to_geo from core.geo_crosswalk where method = 'membership'")
            metro = pd.DataFrame(cur.fetchall(), columns=["geo_id", "area"])
        return metro, pd.DataFrame(columns=["geo_id", "area"])

    def parse(self, raw: RawFile) -> Parsed:
        period = date.fromisoformat(raw.dataset + "-01")
        c = read_penetration(raw.data)
        frames = [c]
        st = c.assign(geo_id="state:" + c["geo_id"].str[7:9]).groupby("geo_id", as_index=False)[["eligibles", "enrolled"]].sum()
        us = pd.DataFrame({"geo_id": ["nation:US"], "eligibles": [c["eligibles"].sum()], "enrolled": [c["enrolled"].sum()]})
        frames += [st, us]
        if self.ctx:
            metro, _ = self.areas()
            m = c.merge(metro, on="geo_id").groupby("area", as_index=False)[["eligibles", "enrolled"]].sum()
            frames.append(m.rename(columns={"area": "geo_id"}))
        allg = pd.concat(frames, ignore_index=True)
        allg["pct"] = (100 * allg["enrolled"] / allg["eligibles"]).round(1)
        parts = []
        for mid, col in (("medicare_eligibles", "eligibles"), ("ma_enrolled", "enrolled"), ("ma_penetration_pct", "pct")):
            if mid in self.metrics:
                parts.append(pd.DataFrame({"metric_id": mid, "geo_id": allg["geo_id"], "period": period,
                                           "value": allg[col].values, "moe": None}))
        obs = self.keep_declared_levels(pd.concat(parts, ignore_index=True).dropna(subset=["value"]))
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=3000, min_places={"county": 3000, "state": 50}, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        p.notes = {"month": raw.dataset, "counties": int(len(c)),
                   "us_penetration_pct": float(us["enrolled"].iloc[0] / us["eligibles"].iloc[0] * 100) if len(us) else None}
        return p
