"""Hospital operating margins from Medicare cost reports (CMS Hospital Provider Cost Report file, free, no key).

CMS publishes a yearly file with one row per hospital cost report (from HCRIS, form 2552-10). We keep acute care
and critical access hospitals (the ones in Overlay's CMS hospital list), group reports by the calendar year their
fiscal year ends, and sum revenue and expenses by area, so a metro's margin is a true total, not an average:

  hc_operating_margin_pct = (net patient revenue - total operating expense) / net patient revenue, percent
Hospitals are placed by their Medicare number (CCN) in the newest CMS hospital list, so a hospital that has since
closed drops out of earlier years too.
"""
from __future__ import annotations

import io
import json
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

CATALOG = "https://data.cms.gov/data.json"
FIRST_YEAR = 2015
METRIC = "hc_operating_margin_pct"


def key(s) -> str:
    return re.sub(r"[^a-z]", "", str(s).lower())


def pick_files(catalog: dict) -> dict[int, str]:
    found = [d for d in catalog.get("dataset", []) if key(d.get("title", "")).startswith("hospitalprovidercostreport")]
    if not found:
        titles = [d.get("title") for d in catalog.get("dataset", []) if "cost report" in str(d.get("title", "")).lower()]
        raise RuntimeError(f"cost report dataset not in the CMS catalog; titles seen: {titles[:10]}")
    out: dict[int, str] = {}
    for dist in [x for d in found for x in d.get("distribution", [])]:
        url = dist.get("downloadURL") or ""
        m = re.search(r"(20\d\d)", str(dist.get("title", "")) + " " + str(dist.get("temporal", "")) + " " + url)
        if url.lower().endswith(".csv") and m and int(m.group(1)) >= FIRST_YEAR:
            out.setdefault(int(m.group(1)), url)
    return out


def col(df: pd.DataFrame, *wants: str) -> str:
    cols = {key(c): c for c in df.columns}
    for w in wants:
        for k, c in cols.items():
            if key(w) in k:
                return c
    raise KeyError(f"none of {wants} in {list(df.columns)[:30]}")


def margins(df: pd.DataFrame) -> pd.DataFrame:
    """ccn, year (fiscal year end), revenue, opex from one cost report file."""
    ccn = col(df, "provider ccn", "ccn")
    fye = col(df, "fiscal year end")
    rev = col(df, "net patient revenue")
    opx = col(df, "total operating expense")
    num = lambda c: pd.to_numeric(df[c].astype(str).str.replace(r"[,$]", "", regex=True), errors="coerce")  # noqa: E731
    out = pd.DataFrame({"ccn": df[ccn].astype(str).str.strip().str.zfill(6),
                        "year": pd.to_datetime(df[fye], errors="coerce").dt.year,
                        "revenue": num(rev), "opex": num(opx).abs()})
    return out.dropna().query("revenue > 0 and opex > 0")


class CmsHcrisLoader(Loader):
    source_id = "cms_hcris"

    def fetch(self) -> list[RawFile]:
        files = pick_files(self.get(CATALOG).json())
        have = {p.year for p in self.ctx.existing_periods([METRIC])} if self.ctx else set()
        newest = max(files) if files else None
        out = []
        for y, url in sorted(files.items()):
            if y in have and y < (newest or 0) - 1:   # the two newest files still fill in as late reports arrive
                continue
            out.append(RawFile(dataset=str(y), data=self.get(url).content, ext="csv", url=url))
        return out

    def places(self) -> pd.DataFrame:
        with self.ctx.conn.cursor() as cur:
            cur.execute("""select h.ccn, h.county_geo, x.to_geo
                           from core.hc_hospital h
                           left join core.geo_crosswalk x on x.from_geo = h.county_geo and x.method = 'membership'""")
            return pd.DataFrame(cur.fetchall(), columns=["ccn", "county", "cbsa"])

    def parse(self, raw: RawFile) -> Parsed:
        df = pd.read_csv(io.BytesIO(raw.data), dtype=str, encoding="latin-1", low_memory=False)
        m = margins(df)
        obs = pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"])
        notes = {"file": raw.dataset, "reports": int(len(m))}
        if self.ctx:
            pl = self.places()
            j = m.merge(pl, on="ccn")
            j["state"] = "state:" + j["county"].str[7:9]
            notes["reports_placed"] = int(len(j))
            frames = []
            for lv in ("county", "cbsa", "state"):
                g = j.dropna(subset=[lv]).groupby([lv, "year"])[["revenue", "opex"]].agg(["sum", "count"])
                g.columns = ["rev", "n", "opex", "n2"]
                g = g[g["n"] >= 1].reset_index().rename(columns={lv: "geo_id"})
                frames.append(g)
            us = j.groupby("year")[["revenue", "opex"]].sum().reset_index().rename(columns={"revenue": "rev"})
            frames.append(us.assign(geo_id="nation:US"))
            a = pd.concat(frames, ignore_index=True)
            a = a[a["year"] >= FIRST_YEAR]
            a["value"] = (100 * (a["rev"] - a["opex"]) / a["rev"]).round(1)
            obs = pd.DataFrame({"metric_id": METRIC, "geo_id": a["geo_id"],
                                "period": [date(int(y), 1, 1) for y in a["year"]], "value": a["value"], "moe": None})
            obs = self.keep_declared_levels(obs.reset_index(drop=True))
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=500, min_places={"state": 45}, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        p.notes = notes
        return p
