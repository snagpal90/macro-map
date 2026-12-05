"""EIA-860M: every US power generator of 1 MW or more, updated monthly.

From the monthly generator inventory workbook (no key needed) we build, by county:
  - operating capacity (nameplate MW)
  - planned additions (MW of generators under construction or planned, any year)
  - planned retirements (MW of operating generators with a scheduled retirement date)
plus planned additions of the fast-to-build types data centers lean on (gas, batteries, solar).

Generators are placed in counties by their latitude/longitude, using the county shapes in the database.
History: one December file per year from 2016, plus the latest months going forward.
"""
from __future__ import annotations

import io
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

INDEX = "https://www.eia.gov/electricity/data/eia860m/"
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
LINK = re.compile(r"""href=["']([^"']*?(""" + "|".join(MONTHS) + r""")_generator(\d{4})\.xlsx)["']""", re.I)
FIRST_YEAR = 2016
GAS_BATT_SOLAR = re.compile(r"natural gas|batter|solar", re.I)


def find_links(html: str) -> dict[date, str]:
    out = {}
    for href, month, year in LINK.findall(html):
        d = date(int(year), MONTHS.index(month.lower()) + 1, 1)
        url = href if href.startswith("http") else "https://www.eia.gov" + (href if href.startswith("/") else
                                                                            "/electricity/data/eia860m/" + href)
        out[d] = url
    return out


def read_sheet(book: dict[str, pd.DataFrame], name: str) -> pd.DataFrame:
    """Sheets start with a few title rows; the header row is the one containing 'Plant ID'."""
    key = next((k for k in book if k.strip().lower().startswith(name.lower())), None)
    if key is None:
        return pd.DataFrame()
    raw = book[key]
    hdr = next((i for i in range(min(10, len(raw))) if (raw.iloc[i].astype(str).str.strip() == "Plant ID").any()), None)
    if hdr is None:
        return pd.DataFrame()
    df = raw.iloc[hdr + 1:].copy()
    df.columns = [str(c).strip() for c in raw.iloc[hdr]]
    df = df[pd.to_numeric(df["Plant ID"], errors="coerce").notna()]
    return df


def col(df: pd.DataFrame, *names: str) -> pd.Series:
    for n in names:
        if n in df.columns:
            return df[n]
    return pd.Series([None] * len(df), index=df.index)


class Eia860mLoader(Loader):
    source_id = "eia_860m"

    def wanted(self, links: dict[date, str]) -> list[date]:
        if not links:
            return []
        latest = max(links)
        keep = {d for d in links if d.month == 12 and d.year >= FIRST_YEAR} | {latest}
        if not self.ctx:
            return [latest]
        have = self.ctx.existing_periods(list(self.metrics))
        # also pick up any month after the newest loaded one
        newest = max(have) if have else None
        if newest:
            keep |= {d for d in links if d > newest}
        return sorted(d for d in keep if d not in have)

    def fetch(self) -> list[RawFile]:
        html = self.get(INDEX).text
        links = find_links(html)
        out = []
        for d in self.wanted(links):
            r = None
            for url in (links[d], links[d].replace("/eia860m/xls/", "/eia860m/archive/xls/")):
                r = self.http.get(url, timeout=300)
                if r.ok and r.content[:2] == b"PK":   # a real .xlsx (zip) file
                    break
                print(f"::warning::EIA-860M {d:%Y-%m}: {url} returned {r.status_code}, "
                      f"{r.headers.get('content-type')}, {len(r.content)} bytes")
                r = None
            if r is None:
                continue
            out.append(RawFile(dataset=d.isoformat()[:7], data=r.content, ext="xlsx", url=links[d]))
        return out

    def counties_for(self, plants: pd.DataFrame) -> dict[str, str]:
        """plant id -> county geo_id, by point-in-shape."""
        if not self.ctx or plants.empty:
            return {}
        with self.ctx.conn.cursor() as cur:
            cur.execute("""
                select p.pid, g.geo_id
                from unnest(%s::text[], %s::float8[], %s::float8[]) as p(pid, lat, lon)
                join core.geography g on g.level = 'county' and g.geom is not null
                     and st_intersects(g.geom, st_setsrid(st_makepoint(p.lon, p.lat), 4326))""",
                        (plants["pid"].tolist(), plants["lat"].tolist(), plants["lon"].tolist()))
            return dict(cur.fetchall())

    def parse(self, raw: RawFile) -> Parsed:
        book = pd.read_excel(io.BytesIO(raw.data), sheet_name=None, header=None, dtype=str)
        op, pl = read_sheet(book, "Operating"), read_sheet(book, "Planned")
        rows = []
        for status, df in (("operating", op), ("planned", pl)):
            if df.empty:
                continue
            rows.append(pd.DataFrame({
                "status": status,
                "pid": df["Plant ID"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True),
                "state": col(df, "Plant State").astype(str).str.strip(),
                "mw": pd.to_numeric(col(df, "Nameplate Capacity (MW)"), errors="coerce"),
                "tech": col(df, "Technology").astype(str),
                "retire_year": pd.to_numeric(col(df, "Planned Retirement Year"), errors="coerce"),
                "lat": pd.to_numeric(col(df, "Latitude"), errors="coerce"),
                "lon": pd.to_numeric(col(df, "Longitude"), errors="coerce"),
            }))
        gens = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
        period = date(int(raw.dataset[:4]), int(raw.dataset[5:7]), 1)
        obs = pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"])
        notes = {}
        if not gens.empty:
            plants = gens.dropna(subset=["lat", "lon"]).drop_duplicates("pid")[["pid", "lat", "lon"]]
            where = self.counties_for(plants)
            gens["geo_id"] = gens["pid"].map(where)
            notes["generators"] = int(len(gens))
            notes["placed_in_county_share"] = round(float(gens["geo_id"].notna().mean()), 4)
            g = gens.dropna(subset=["geo_id", "mw"])
            parts = {
                "power_capacity_mw": g[g["status"] == "operating"],
                "power_planned_mw": g[g["status"] == "planned"],
                "power_planned_fast_mw": g[(g["status"] == "planned") & g["tech"].str.contains(GAS_BATT_SOLAR)],
                "power_retiring_mw": g[(g["status"] == "operating") & g["retire_year"].notna()],
            }
            frames = []
            for mid, sub in parts.items():
                if mid not in self.metrics:
                    continue
                s = sub.groupby("geo_id")["mw"].sum()
                frames.append(pd.DataFrame({"metric_id": mid, "geo_id": s.index, "period": period,
                                            "value": s.values.round(1), "moe": None}))
            if frames:
                obs = self.keep_declared_levels(pd.concat(frames, ignore_index=True))
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=500, min_places={"county": 1500}, max_null_share=0.0,
                                             revision_tolerance=0.5, max_big_revision_share=0.5))
        p.notes = notes
        return p
