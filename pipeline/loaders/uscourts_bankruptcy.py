"""US Courts bankruptcy filings by county (report F-5A), free, quarterly.

Each quarter the courts publish filings for the 12 months ending that quarter, by county and chapter, split into
business and non-business (consumer) cases. It's a PDF; we read the county rows: name, 5-digit county code (an
asterisk marks a county outside the district that filed it, so a county can appear under two districts and we
add them up), then 14 numbers:
  total: all, ch 7, ch 11, ch 13, other | business: all, ch 7, ch 11, ch 13, other | consumer: all, ch 7, ch 11, ch 13
Period = first day of the quarter's last month (e.g. 2026-09-01 = 12 months ending Sept 30, 2026).
"""
from __future__ import annotations

import io
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

BASE = "https://www.uscourts.gov/sites/default/files/"
FOLDERS = ["document/", "data_tables/"]   # plus upload-month folders like 2025-01/, tried per quarter
SUFFIXES = ["", "_0", "_1"]
QUARTER_ENDS = ["0331", "0630", "0930", "1231"]
FIRST_YEAR = 2019
NUM = r"(?:[\d,]+|-)"
ROW = re.compile(r"(?:^|\s)(\d{5})\*?\s+(" + NUM + r"(?:\s+" + NUM + r"){13})\s*$")
COLS = ["all", "ch7", "ch11", "ch13", "other", "b_all", "b_ch7", "b_ch11", "b_ch13", "b_other",
        "c_all", "c_ch7", "c_ch11", "c_ch13"]
METRICS = {"bk_business_12m": "b_all", "bk_ch11_12m": "ch11", "bk_consumer_12m": "c_all"}
BROWSER = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}


def quarters(today: date) -> list[date]:
    out = []
    for y in range(FIRST_YEAR, today.year + 1):
        for md in QUARTER_ENDS:
            d = date(y, int(md[:2]), 1)
            if d < today.replace(day=1):
                out.append(d)
    return out


def rows_from_text(text: str) -> pd.DataFrame:
    recs = []
    for line in text.splitlines():
        m = ROW.search(line.strip())
        if not m:
            continue
        nums = [0 if t == "-" else int(t.replace(",", "")) for t in m.group(2).split()]
        recs.append([m.group(1)] + nums)
    df = pd.DataFrame(recs, columns=["fips"] + COLS)
    return df.groupby("fips", as_index=False).sum()


class UsCourtsBankruptcyLoader(Loader):
    source_id = "uscourts_bankruptcy"

    def fetch(self) -> list[RawFile]:
        have = self.ctx.existing_periods(list(self.metrics)) if self.ctx else set()
        want = [q for q in quarters(date.today()) if q not in have]
        if not self.ctx:
            want = want[-1:]
        out = []
        for q in want:
            md = f"{q.month:02d}{31 if q.month in (3, 12) else 30}"
            months = [date(q.year + (q.month + k > 12), (q.month + k - 1) % 12 + 1, 1) for k in (1, 2, 3)]
            urls = [f"{BASE}{folder}bf_f5a_{md}.{q.year}{sfx}.pdf" for folder in FOLDERS + [f"{m:%Y-%m}/" for m in months]
                    for sfx in SUFFIXES]
            for url in urls:
                try:
                    r = self.http.get(url, timeout=120, headers=BROWSER)
                except Exception as e:  # noqa: BLE001
                    print(f"::warning::F-5A {q:%Y-%m}: {e}")
                    break
                if r.ok and r.content[:4] == b"%PDF":
                    out.append(RawFile(dataset=f"{q:%Y-%m}", data=r.content, ext="pdf", url=url))
                    break
            else:
                if q >= date(date.today().year - 1, 1, 1):
                    print(f"  F-5A {q:%Y-%m}: not posted (yet)")
        return out

    def parse(self, raw: RawFile) -> Parsed:
        import pdfplumber   # comes with gridstatus

        with pdfplumber.open(io.BytesIO(raw.data)) as pdf:
            text = "\n".join((p.extract_text() or "") for p in pdf.pages)
        df = rows_from_text(text)
        df = df[df["fips"].str[:2].astype(int).between(1, 78)]
        period = date(int(raw.dataset[:4]), int(raw.dataset[5:7]), 1)
        frames = []
        for mid, col in METRICS.items():
            if mid in self.metrics:
                frames.append(pd.DataFrame({"metric_id": mid, "geo_id": "county:" + df["fips"], "period": period,
                                            "value": df[col].astype(float), "moe": None}))
        obs = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(
            columns=["metric_id", "geo_id", "period", "value", "moe"])
        if self.ctx and len(obs):
            known = {f"county:{c}" for c in self.ctx.geo_codes("county")}
            obs = obs[obs["geo_id"].isin(known)]
        obs = self.keep_declared_levels(obs.reset_index(drop=True)) if len(obs) else obs
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=1000, min_places={"county": 1500}, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        p.notes = {"county_rows": int(len(df)), "total_filings": int(df["all"].sum()),
                   "business_filings": int(df["b_all"].sum()), "chapter_11": int(df["ch11"].sum())}
        return p
