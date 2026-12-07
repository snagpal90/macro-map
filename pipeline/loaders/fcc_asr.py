"""Towers from the FCC Antenna Structure Registration (ASR) database (free, no key; weekly full file).

Every antenna structure taller than 200 ft, or near an airport, must be registered with the FCC: most macro cell
towers, plus broadcast towers and some utility and government masts. Shorter monopoles, rooftop sites and small
cells are not in it, so it undercounts cell sites. Each record has an owner, a location, a structure type and
the dates it was approved ("granted"), built and taken down.

  towers_standing   registered towers standing at year-end (built, not taken down)
  towers_built      towers built during the year
  towers_planned    towers approved in the past 3 years and not built by year-end (the near-term pipeline)
  towers_big3       towers whose current owner is American Tower, Crown Castle or SBA (latest year only)

History is rebuilt from the dates in today's file; towers taken down long ago and since deleted from the
database are missing, so early years slightly understate. Owner is today's owner.
The parsing helpers are shared with web/scripts/towers_geojson.py, which draws the tower dots.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

URL = "https://data.fcc.gov/download/pub/uls/complete/r_tower.zip"
FIRST_YEAR = 2012
PLANNED_YEARS = 3

# Fixed positions (0-based) in the pipe-delimited files, per the FCC public access layout. The structure type
# column has moved between layout versions, so it is found from the data.
RA_REG, RA_USI, RA_STATUS, RA_ENTERED, RA_ISSUED, RA_BUILT, RA_DOWN = 3, 4, 8, 9, 11, 12, 13
CO_USI, CO_LAT, CO_LON = 4, 6, 11
TYPES = {"TOWER", "GTOWER", "LTOWER", "MTOWER", "MAST", "BMAST", "POLE", "UPOLE", "BPOLE", "BTWR", "BANT",
         "NNTANN", "NTOWER", "TREE", "TANK", "STACK", "SIGN", "RIG", "SILO", "BRIDG", "B", "PIPE", "PDOME",
         "NNGTANN", "NNLTANN", "NNMTANN"}
OWNERS = [
    ("American Tower", r"AMERICAN TOWER|SPECTRASITE|\bATC\b|INSITE TOWERS|TELECOM TOWERS"),
    ("Crown Castle", r"CROWN CASTLE|\bCC HOLDINGS|GLOBAL SIGNAL|PINNACLE TOWERS|\bCCATT\b|\bCCTMO\b"),
    ("SBA", r"\bSBA\b"),
    ("Vertical Bridge", r"VERTICAL BRIDGE"),
    ("Carrier-owned", r"AT&T|AT & T|NEW CINGULAR|CELLCO|VERIZON|T-MOBILE|T MOBILE|SPRINT|US CELLULAR|UNITED STATES CELLULAR|DISH WIRELESS"),
]
BIG3 = {"American Tower", "Crown Castle", "SBA"}


def read_dat(z: zipfile.ZipFile, name: str) -> pd.DataFrame:
    member = next(n for n in z.namelist() if n.upper().endswith(name.upper()))
    with z.open(member) as f:
        return pd.read_csv(f, sep="|", header=None, names=range(70), dtype=str, quoting=3,
                           encoding="latin-1", on_bad_lines="skip", low_memory=False)


def owner_group(name: str) -> str:
    n = str(name or "").upper()
    for label, pat in OWNERS:
        if re.search(pat, n):
            return label
    return "Other owners"


def dms(df: pd.DataFrame, start: int) -> pd.Series:
    d, m, s = (pd.to_numeric(df[start + i], errors="coerce") for i in range(3))
    sign = df[start + 3].astype(str).str.strip().str.upper().map({"S": -1, "W": -1}).fillna(1)
    return sign * (d + m.fillna(0) / 60 + s.fillna(0) / 3600)


def type_column(ra: pd.DataFrame) -> int:
    """The column whose values are mostly structure type codes."""
    best, share = 22, 0.0
    for c in range(18, 40):
        v = ra[c].dropna().astype(str).str.strip().str.upper()
        s = float(v.isin(TYPES).mean()) if len(v) else 0.0
        if s > share:
            best, share = c, s
    return best


def usi_column(en: pd.DataFrame, usis: set[str]) -> int:
    """The column whose values best match the registrations' unique system identifiers."""
    return max(range(2, 8), key=lambda c: float(en[c].astype(str).str.strip().isin(usis).mean()))


def owner_columns(en: pd.DataFrame) -> tuple[int, int]:
    """(entity type column, entity name column): type codes are mostly O/R/A; the name comes two columns later
    in the FCC layout, with a fallback to the first mostly-text column after the type."""
    tcol = max(range(5, 9), key=lambda c: float(en[c].astype(str).str.strip().isin(["O", "R", "A", "L", "C"]).mean()))
    for c in [tcol + 2] + list(range(tcol + 1, tcol + 6)):
        v = en[c].dropna().astype(str)
        if len(v) and float(v.str.contains(r"[A-Za-z]{3}").mean()) > 0.7:
            return tcol, c
    return tcol, tcol + 2


def towers(data: bytes) -> tuple[pd.DataFrame, dict]:
    """One row per registered structure: reg, status, type, owner, owner_group, lat, lon, issued, built, down."""
    z = zipfile.ZipFile(io.BytesIO(data))
    ra, co, en = read_dat(z, "RA.dat"), read_dat(z, "CO.dat"), read_dat(z, "EN.dat")
    tcol = type_column(ra)
    dt = lambda s: pd.to_datetime(s, format="%m/%d/%Y", errors="coerce")  # noqa: E731
    t = pd.DataFrame({"usi": ra[RA_USI].astype(str).str.strip(), "reg": ra[RA_REG].astype(str).str.strip(),
                      "status": ra[RA_STATUS].astype(str).str.strip().str.upper(),
                      "type": ra[tcol].astype(str).str.strip().str.upper(),
                      "entered": dt(ra[RA_ENTERED]), "issued": dt(ra[RA_ISSUED]),
                      "built": dt(ra[RA_BUILT]), "down": dt(ra[RA_DOWN])})
    t = t[t["usi"].str.fullmatch(r"\d+")].drop_duplicates("usi", keep="last")
    c = pd.DataFrame({"usi": co[CO_USI].astype(str).str.strip(), "lat": dms(co, CO_LAT), "lon": dms(co, CO_LON)})
    c = c.dropna().drop_duplicates("usi", keep="last")
    ucol = usi_column(en, set(t["usi"]))
    etype, ename = owner_columns(en)
    e = pd.DataFrame({"usi": en[ucol].astype(str).str.strip(), "kind": en[etype].astype(str).str.strip().str.upper(),
                      "owner": en[ename].astype(str).str.strip()})
    owners = e[e["kind"] == "O"] if (e["kind"] == "O").any() else e
    e = owners.drop_duplicates("usi", keep="last")[["usi", "owner"]]
    e_kinds = str(en[etype].astype(str).str.strip().value_counts().head(6).to_dict())
    t = t.merge(c, on="usi", how="inner").merge(e, on="usi", how="left")
    t = t[t["lat"].between(-15, 72) & t["lon"].between(-180, -60)]
    t["owner"] = t["owner"].fillna("")
    t["owner_group"] = t["owner"].map(owner_group)
    notes = {"structures": int(len(t)), "type_column": tcol, "owner_columns": f"usi {ucol}, type {etype}, name {ename}",
             "en_kind_counts": e_kinds,
             "status_counts": t["status"].value_counts().head(8).to_dict(),
             "type_counts": t["type"].value_counts().head(8).to_dict(),
             "owner_group_counts": t["owner_group"].value_counts().to_dict(),
             "with_built_date": round(float(t["built"].notna().mean()), 3),
             "owner_matched": round(float((t["owner"] != "").mean()), 3),
             "en_sample": " // ".join("|".join(str(v) for v in r[:12]) for r in en.head(3).fillna("").values.tolist()),
             "ra_sample": "|".join(str(v) for v in ra.head(1).fillna("").values.tolist()[0][:36])}
    return t, notes


def is_built(t: pd.DataFrame) -> pd.Series:
    """Built if it has a construction date, or is marked constructed (C)."""
    return t["built"].notna() | t["status"].eq("C")


class FccAsrLoader(Loader):
    source_id = "fcc_asr"

    def fetch(self) -> list[RawFile]:
        r = self.get(URL)
        return [RawFile(dataset="r_tower_v2", data=r.content, ext="zip", url=URL)]

    def counties(self, t: pd.DataFrame) -> dict[str, str]:
        if not self.ctx or t.empty:
            return {}
        with self.ctx.conn.cursor() as cur:
            cur.execute("""
                select p.id, g.geo_id
                from unnest(%s::text[], %s::float8[], %s::float8[]) as p(id, lat, lon)
                join core.geography g on g.level = 'county' and g.geom is not null
                     and st_intersects(g.geom, st_setsrid(st_makepoint(p.lon, p.lat), 4326))""",
                        (t["usi"].tolist(), t["lat"].astype(float).tolist(), t["lon"].astype(float).tolist()))
            return dict(cur.fetchall())

    def parse(self, raw: RawFile) -> Parsed:
        t, notes = towers(raw.data)
        t["geo_id"] = t["usi"].map(self.counties(t))
        notes["placed_in_county_share"] = round(float(t["geo_id"].notna().mean()), 4) if len(t) else 0
        x = t[t["geo_id"].notna()].copy()
        # built date: the construction date, else (marked constructed) the approval date, else the entry date
        x["b"] = x["built"].where(x["built"].notna(), x["issued"].where(is_built(x)).fillna(x["entered"].where(is_built(x))))
        last = date.today().year - (0 if date.today().month == 12 else 1)
        frames = []

        def add(mid: str, s: pd.Series, period: date):
            if mid in self.metrics and len(s):
                frames.append(pd.DataFrame({"metric_id": mid, "geo_id": s.index, "period": period,
                                            "value": s.values.astype(float), "moe": None}))

        for y in range(FIRST_YEAR, last + 1):
            end, start = pd.Timestamp(y, 12, 31), pd.Timestamp(y, 1, 1)
            period = date(y, 12, 1)
            standing = x[(x["b"] <= end) & ~(x["down"] <= end)]
            add("towers_standing", standing.groupby("geo_id").size(), period)
            add("towers_built", x[(x["b"] >= start) & (x["b"] <= end)].groupby("geo_id").size(), period)
            planned = x[(x["issued"] <= end) & (x["issued"] > end - pd.DateOffset(years=PLANNED_YEARS))
                        & ~(x["b"] <= end) & ~(x["down"] <= end) & ~x["status"].isin(["D", "I", "T"])]
            add("towers_planned", planned.groupby("geo_id").size(), period)
            if y == last:
                add("towers_big3", standing[standing["owner_group"].isin(BIG3)].groupby("geo_id").size(), period)
        obs = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        obs = self.keep_declared_levels(obs) if len(obs) else obs
        notes["standing_now"] = int(((x["b"].notna()) & x["down"].isna()).sum())
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=10000, min_places={"county": 2500}, max_null_share=0.0,
                                             revision_tolerance=0.5, max_big_revision_share=0.6))
        p.notes = {k: (str(v) if isinstance(v, dict) else v) for k, v in notes.items()}
        return p
