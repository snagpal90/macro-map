"""Mobile coverage from the FCC National Broadband Map (Broadband Data Collection).

Twice a year (data as of June 30 and December 31, from mid-2022) carriers file modeled coverage maps; the FCC
publishes a "Mobile Broadband Summary by Geography Type" file: the share of each area's land covered by at least
one carrier, by technology and speed, outdoors and in a moving car. We use the outdoor (stationary) shares for
the whole area ("Total"):

  mobile_5g_area_pct       share of land with 5G at 7/1 Mbps+ from at least one carrier
  mobile_5g_fast_area_pct  share of land with 5G at 35/3 Mbps+ (the FCC's faster 5G tier)
  mobile_4g_area_pct       share of land with 4G LTE

It's carriers' own modeled coverage (with challenge corrections), so it overstates what a phone sees indoors.
The map site screens out automated downloads, so this reads hand-downloaded files from repo-root manual/:
bdc_us_mobile_broadband_summary_by_geography_<as-of date>_<revision date>.zip (or the CSV inside it).
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date
from pathlib import Path

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

MANUAL = Path(__file__).resolve().parents[2] / "manual"
NAME = re.compile(r"mobile_broadband_summary_by_geography_(?!place)(\d{8}|[jd]\d{2}(?=_)|[a-z]+\d{4})", re.I)
FIELDS = {"mobile_5g_area_pct": ("5g", "spd1", "st"), "mobile_5g_fast_area_pct": ("5g", "spd2", "st"),
          "mobile_4g_area_pct": ("4g", None, "st")}
LEVELS = {"county": "county", "cbsa": "cbsa", "state": "state", "nation": "nation", "national": "nation",
          "nationwide": "nation", "us": "nation"}
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def as_of(name: str) -> date | None:
    m = NAME.search(name)
    if not m:
        return None
    s = m.group(1).lower()
    if s.isdigit():
        return date(int(s[:4]), int(s[4:6]), 1)
    if len(s) == 3:   # J26 = data as of June 30, 2026; D25 = December 31, 2025
        return date(2000 + int(s[1:]), 6 if s[0] == "j" else 12, 1)
    mm = MONTHS.get(s[:3])
    return date(int(s[-4:]), mm, 1) if mm else None


def pick_col(cols: list[str], tech: str, spd: str | None, env: str) -> str | None:
    for c in cols:
        cl = c.lower()
        if tech in cl and f"_{env}_" in cl + "_" and "area" in cl and "pct" in cl and (spd is None or spd in cl):
            return c
    return None


def geo_id(level: str, code: str) -> str | None:
    code = re.sub(r"\D", "", str(code))
    if level == "nation":
        return "nation:US"
    if level == "state" and code:
        return f"state:{code.zfill(2)}"
    if level in ("county", "cbsa") and code:
        return f"{level}:{code.zfill(5)}"
    return None


def read_summary(data: bytes) -> pd.DataFrame:
    if data[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(data))
        member = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        with z.open(member) as f:
            return pd.read_csv(f, dtype=str, low_memory=False)
    return pd.read_csv(io.BytesIO(data), dtype=str, low_memory=False)


class FccBdcMobileLoader(Loader):
    source_id = "fcc_bdc_mobile"

    def fetch(self) -> list[RawFile]:
        files = sorted(p for p in MANUAL.glob("*") if as_of(p.name)) if MANUAL.exists() else []
        if not files:
            print("::warning::No FCC mobile broadband summary file in manual/; mobile coverage not loaded")
        return [RawFile(dataset=f"asof{as_of(p.name):%Y%m}", data=p.read_bytes(), ext=p.suffix.lstrip("."),
                        url=f"manual/{p.name}") for p in files]

    def parse(self, raw: RawFile) -> Parsed:
        period = date(int(raw.dataset[4:8]), int(raw.dataset[8:10]), 1)
        df = read_summary(raw.data)
        cols = list(df.columns)
        kind = next((c for c in cols if c.lower() == "area_data_type"), None)
        if kind:
            df = df[df[kind].str.strip().str.lower() == "total"]
        gtype = next((c for c in cols if c.lower() in ("geography_type", "geo_type")), None)
        gid = next((c for c in cols if c.lower() in ("geography_id", "geoid", "geo_id")), None)
        if not gtype or not gid:
            raise ValueError(f"unexpected columns: {cols[:20]}")
        key = df[gtype].fillna("").str.strip().str.lower().str.replace(" ", "")
        lvl = key.map(lambda s: next((v for k, v in LEVELS.items() if s.startswith(k)), None))
        df = df.assign(geo_id=[geo_id(l, c) if l else None for l, c in zip(lvl, df[gid])]).dropna(subset=["geo_id"])
        frames, found = [], {}
        for mid, (tech, spd, env) in FIELDS.items():
            c = pick_col(cols, tech, spd, env)
            found[mid] = c
            if mid not in self.metrics or not c:
                continue
            v = pd.to_numeric(df[c], errors="coerce")
            if v.notna().any() and v.max() <= 1.0001:
                v = v * 100
            frames.append(pd.DataFrame({"metric_id": mid, "geo_id": df["geo_id"], "period": period,
                                        "value": v.round(1), "moe": None}).dropna(subset=["value"]))
        obs = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        obs = self.keep_declared_levels(obs) if len(obs) else obs
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=3000, min_places={"county": 3000}, max_null_share=0.0,
                                             revision_tolerance=0.5, max_big_revision_share=0.6))
        p.notes = {"as_of": str(period), "columns_used": json.dumps(found),
                   "geography_types": json.dumps(df[gtype].value_counts().head(8).to_dict())}
        return p
