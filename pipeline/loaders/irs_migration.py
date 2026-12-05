"""IRS SOI county-to-county migration: people (exemptions on tax returns) and income (AGI) that moved into and
out of each county between two filing years. Built from address changes on consecutive tax returns, so it
misses people who don't file and newborns, and it lags about two years.

File "2324" compares 2023 and 2024 filings, which reflect moves during roughly 2022-2023; we store it at
2023. County pairs under 20 returns are suppressed and pooled into "other flows" (kept in the totals).

Besides county totals, the county-to-county pairs for the latest few years go to core.migration_flow for the
"where from / where to" view.
"""
from __future__ import annotations

import io
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

URL = "https://www.irs.gov/pub/irs-soi/county{d}flow{yy}.csv"
FIRST = 2011          # 1112 file
PAIR_YEARS = 3        # county-to-county pairs kept for the newest N years


def code(y1: int) -> str:
    return f"{y1 % 100:02d}{(y1 + 1) % 100:02d}"


def cid(st, co) -> pd.Series:
    return "county:" + st.astype(int).astype(str).str.zfill(2) + co.astype(int).astype(str).str.zfill(3)


class IrsMigrationLoader(Loader):
    source_id = "irs_migration"

    def wanted(self, today: date | None = None) -> list[int]:
        today = today or date.today()
        years = list(range(FIRST, today.year - 1))
        if not self.ctx:
            return years[-1:]
        have = {p.year for p in self.ctx.existing_periods(list(self.metrics))}
        return [y for y in years if y + 1 not in have or y >= years[-PAIR_YEARS]]

    def fetch(self) -> list[RawFile]:
        out = []
        for y1 in self.wanted():
            parts = {}
            for d in ("in", "out"):
                url = URL.format(d=d, yy=code(y1))
                r = self.http.get(url, timeout=180)
                if r.status_code == 404 or len(r.content) < 10000 or b"<html" in r.content[:500].lower():
                    parts = {}
                    break   # not published yet
                r.raise_for_status()
                parts[d] = r.content
            if parts:
                # one raw file holding both: inflow, a marker line, outflow
                out.append(RawFile(dataset=code(y1), data=parts["in"] + b"\n#OUTFLOW\n" + parts["out"], ext="csv",
                                   url=URL.format(d="{in|out}", yy=code(y1))))
        return out

    @staticmethod
    def split(raw: RawFile) -> tuple[pd.DataFrame, pd.DataFrame]:
        a, b = raw.data.split(b"\n#OUTFLOW\n", 1)
        read = lambda x: pd.read_csv(io.BytesIO(x), dtype=str, encoding="latin-1")  # noqa: E731
        inf, outf = read(a), read(b)
        for df in (inf, outf):
            # newer files start with a UTF-8 byte-order mark, which latin-1 reads as junk on the first column
            df.columns = [re.sub(r"^[^a-z0-9]+", "", c.replace("\ufeff", "").strip().lower()) for c in df.columns]
            missing = {"y1_statefips", "y1_countyfips", "y2_statefips", "y2_countyfips", "n1", "n2", "agi"} - set(df.columns)
            if missing:
                raise ValueError(f"IRS file {raw.dataset} is missing columns {sorted(missing)}; has {list(df.columns)[:12]}")
            for c in ("y1_statefips", "y1_countyfips", "y2_statefips", "y2_countyfips", "n1", "n2", "agi"):
                df[c] = pd.to_numeric(df[c], errors="coerce")
        return inf, outf

    def parse(self, raw: RawFile) -> Parsed:
        inf, outf = self.split(raw)
        y = 2000 + int(raw.dataset[:2])          # "2324" -> 2023
        period = date(y, 1, 1)
        # county totals: inflow file rows for destination county (y2) with origin code 96/000 (US + foreign)
        tin = inf[(inf["y1_statefips"] == 96) & (inf["y1_countyfips"] == 0) & (inf["y2_statefips"] <= 56)]
        tout = outf[(outf["y2_statefips"] == 96) & (outf["y2_countyfips"] == 0) & (outf["y1_statefips"] <= 56)]
        a = pd.DataFrame({"geo_id": cid(tin["y2_statefips"], tin["y2_countyfips"]).values,
                          "in_n": tin["n2"].values, "in_agi": tin["agi"].values})
        b = pd.DataFrame({"geo_id": cid(tout["y1_statefips"], tout["y1_countyfips"]).values,
                          "out_n": tout["n2"].values, "out_agi": tout["agi"].values})
        t = a.merge(b, on="geo_id", how="outer")
        t = t.replace(-1, pd.NA)
        vals = {
            "irs_in_people": t["in_n"],
            "irs_out_people": t["out_n"],
            "irs_net_people": t["in_n"] - t["out_n"],
            "irs_net_agi": (t["in_agi"] - t["out_agi"]) * 1000,
        }
        frames = [pd.DataFrame({"metric_id": k, "geo_id": t["geo_id"], "period": period,
                                "value": pd.to_numeric(v, errors="coerce"), "moe": None})
                  for k, v in vals.items() if k in self.metrics]
        obs = pd.concat(frames, ignore_index=True).dropna(subset=["value"])
        obs = self.keep_declared_levels(obs)
        out = Parsed(obs=obs, geos=empty_geos(),
                     expectations=Expectations(min_rows=3000, min_places={"county": 3000}, max_null_share=0.0))
        # county-to-county pairs (destination y2 <- origin y1), real counties only, not non-migrants
        p = inf[(inf["y1_statefips"] <= 56) & (inf["y2_statefips"] <= 56) & (inf["n2"] > 0)
                & ~((inf["y1_statefips"] == inf["y2_statefips"]) & (inf["y1_countyfips"] == inf["y2_countyfips"]))]
        flows = pd.DataFrame({"year": y, "from_geo": cid(p["y1_statefips"], p["y1_countyfips"]).values,
                              "to_geo": cid(p["y2_statefips"], p["y2_countyfips"]).values,
                              "people": p["n2"].astype(int).values,
                              "agi": (p["agi"].clip(lower=0).fillna(0) * 1000).astype("int64").values})
        flows = flows.groupby(["year", "from_geo", "to_geo"], as_index=False)[["people", "agi"]].sum()
        out.notes = {"county_pairs": int(len(flows))}
        # pairs only for the newest few years (older ones would be deleted right away)
        newest = date.today().year - 2
        out.flows = flows if y > newest - PAIR_YEARS else None
        return out
