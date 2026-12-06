"""Hospitals, hospital beds and surgery centers by county, from the CMS Provider of Services file (free, no key).

The POS file lists every Medicare-certified facility with its county (FIPS). Each quarter's file is a snapshot;
we keep the newest snapshot of each year (December when there is one) plus the newest file overall.

  hc_hospitals     active short-term acute care and critical access hospitals
  hc_hospital_beds total beds at those hospitals
  hc_asc_count     active ambulatory surgical centers (Medicare-certified)
County values sum to metro, state and US totals in the nightly derive step.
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
TITLE = "Provider of Services File - Hospital & Non-Hospital Facilities"
DATASET_ID = "8ba0f9b4-9493-4aa0-9f82-44ea9468d1b5"   # data.cms.gov id of the POS hospital & non-hospital dataset
FIRST_YEAR = 2015
HOSPITAL, ASC = "01", "15"
ACUTE_SUBTYPES = {"01", "11"}   # short term, critical access
COLS = ["PRVDR_CTGRY_CD", "PRVDR_CTGRY_SBTYP_CD", "PGM_TRMNTN_CD", "BED_CNT", "FIPS_STATE_CD", "FIPS_CNTY_CD",
        "PRVDR_NUM", "FAC_NAME"]
ASC_RANGE = (3000, 10000)       # sanity check that code 15 really is surgery centers (about 6,000 nationally)


def snapshot_date(dist: dict) -> date | None:
    t = str(dist.get("temporal") or "")
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})\s*$", t) or re.search(r"(\d{4})-(\d{2})-(\d{2})", str(dist.get("title") or ""))
    return date(int(m.group(1)), int(m.group(2)), 1) if m else None


def pick_files(catalog: dict, first_year: int = FIRST_YEAR) -> dict[date, str]:
    """Snapshot month -> CSV URL: the newest file of each year, plus the newest overall."""
    key = lambda t: re.sub(r"[^a-z]", "", str(t).lower().replace("&amp;", "&"))  # noqa: E731
    want = key(TITLE)
    found = [d for d in catalog.get("dataset", []) if DATASET_ID in json.dumps(d)]
    if not found:
        found = [d for d in catalog.get("dataset", []) if key(d.get("title", "")).startswith(want)]
    if not found:   # looser: any POS dataset about hospitals
        found = [d for d in catalog.get("dataset", [])
                 if "providerofservices" in key(d.get("title", "")) and "hospital" in key(d.get("title", ""))]
    if not found:
        titles = [d.get("title") for d in catalog.get("dataset", []) if "services" in str(d.get("title", "")).lower()]
        raise RuntimeError(f"POS dataset not in the CMS catalog; provider titles seen: {titles[:10]}")
    files: dict[date, str] = {}
    for dist in [x for d in found for x in d.get("distribution", [])]:
        url = dist.get("downloadURL") or ""
        if not url.lower().endswith(".csv"):
            continue
        d = snapshot_date(dist)
        if d and d.year >= first_year:
            files[d] = url
    newest_per_year = {}
    for d in sorted(files):
        newest_per_year[d.year] = d
    return {d: files[d] for d in sorted(set(newest_per_year.values()))}


def tally(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    df = df.rename(columns=str.upper)
    for c in COLS:
        if c not in df:
            df[c] = None
    s = lambda c, n: df[c].astype(str).str.strip().str.replace(r"\.0$", "", regex=True).str.zfill(n)  # noqa: E731
    cat, sub, term = s("PRVDR_CTGRY_CD", 2), s("PRVDR_CTGRY_SBTYP_CD", 2), s("PGM_TRMNTN_CD", 2)
    geo = "county:" + s("FIPS_STATE_CD", 2) + s("FIPS_CNTY_CD", 3)
    active = term == "00"
    acute = active & (cat == HOSPITAL) & sub.isin(ACUTE_SUBTYPES)
    asc = active & (cat == ASC)
    beds = pd.to_numeric(df["BED_CNT"], errors="coerce").fillna(0)
    out = pd.DataFrame({"geo_id": geo, "hc_hospitals": acute.astype(int), "hc_hospital_beds": beds.where(acute, 0),
                        "hc_asc_count": asc.astype(int)})
    hospitals = pd.DataFrame({"ccn": df["PRVDR_NUM"].astype(str).str.strip(), "name": df["FAC_NAME"],
                              "county_geo": geo, "beds": beds.astype(int)})[acute]
    out = out[out["geo_id"].str.fullmatch(r"county:\d{5}")]
    g = out.groupby("geo_id").sum()
    notes = {"hospitals": int(acute.sum()), "beds": int(beds[acute].sum()), "asc": int(asc.sum())}
    tally.hospitals = hospitals   # the hospital list of the file just tallied, for save_hospitals
    return g, notes


class CmsPosLoader(Loader):
    source_id = "cms_pos"

    def fetch(self) -> list[RawFile]:
        files = pick_files(self.get(CATALOG).json())
        have = self.ctx.existing_periods(list(self.metrics)) if self.ctx else set()
        newest = max(files) if files else None
        out = []
        for d, url in files.items():
            if d in have and d != newest:
                continue
            r = self.get(url)
            out.append(RawFile(dataset=d.isoformat()[:7], data=r.content, ext="csv", url=url))
        return out

    def save_hospitals(self, h: pd.DataFrame, period: date) -> bool:
        """Keep the hospital list from the newest snapshot only."""
        with self.ctx.conn.cursor() as cur:
            cur.execute("select max(period) from core.hc_hospital")
            have = cur.fetchone()[0]
            if have and have > period:
                return False
            cur.execute("delete from core.hc_hospital")
            with cur.copy("copy core.hc_hospital (ccn, name, county_geo, beds, period) from stdin") as cp:
                for r in h.drop_duplicates("ccn").itertuples(index=False):
                    cp.write_row((r.ccn, None if pd.isna(r.name) else str(r.name).title(), r.county_geo, int(r.beds), period))
        return True

    def parse(self, raw: RawFile) -> Parsed:
        period = date.fromisoformat(raw.dataset + "-01")
        head = pd.read_csv(io.BytesIO(raw.data), nrows=0, encoding="latin-1").columns
        use = [c for c in head if c.upper() in COLS]
        df = pd.read_csv(io.BytesIO(raw.data), usecols=use, dtype=str, encoding="latin-1", low_memory=False)
        g, notes = tally(df)
        hospitals = tally.hospitals
        metrics = [m for m in ("hc_hospitals", "hc_hospital_beds", "hc_asc_count") if m in self.metrics]
        if not ASC_RANGE[0] <= notes["asc"] <= ASC_RANGE[1]:
            metrics = [m for m in metrics if m != "hc_asc_count"]   # category code didn't look like surgery centers
            notes["asc_skipped"] = True
        parts = [pd.DataFrame({"metric_id": m, "geo_id": g.index, "period": period, "value": g[m].values, "moe": None})
                 for m in metrics]
        obs = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"])
        obs = self.keep_declared_levels(obs[obs["value"] > 0].reset_index(drop=True))
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=1000, min_places={"county": 1000}, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        p.notes = {"snapshot": raw.dataset, **notes}
        p.write = lambda conn: int(self.save_hospitals(hospitals, period))   # runs only if the checks pass
        return p
