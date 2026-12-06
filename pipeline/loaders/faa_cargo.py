"""Air cargo by airport: FAA all-cargo landed weight, calendar years (free, no key).

The FAA publishes, for every airport with all-cargo flights over 100 million lbs a year, the total certified
maximum landing weight of all-cargo aircraft that landed there (FedEx, UPS, Amazon Air, Atlas and so on). It
measures cargo flight capacity, not the weight of the cargo itself, and leaves out freight carried in the bellies
of passenger planes. Airports are placed in counties by their location in the BTS aviation facilities layer.

  air_cargo_landed_tons   landed weight of all-cargo aircraft, metric tons (county; metro, state, nation totals)
"""
from __future__ import annotations

import io
import json
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

PAGES = ["https://www.faa.gov/airports/planning_capacity/passenger_allcargo_stats/passenger",
         "https://www.faa.gov/airports/planning_capacity/passenger_allcargo_stats/passenger/previous_years"]
AIRPORTS = ("https://services.arcgis.com/xOi1kZaI0eWDREZv/ArcGIS/rest/services/NTAD_Aviation_Facilities/"
            "FeatureServer/0/query")
METRIC = "air_cargo_landed_tons"
FIRST_YEAR = 2015
LB_TO_T = 0.00045359237


def cargo_links(html: str, base: str = "https://www.faa.gov") -> dict[int, str]:
    """Calendar year -> link to its all-cargo Excel file; a final file beats a preliminary one."""
    out: dict[int, tuple[bool, str]] = {}
    for href in re.findall(r'href="([^"]+\.xlsx?)"', html, flags=re.I):
        name = href.rsplit("/", 1)[-1].lower()
        if "cargo" not in name:
            continue
        m = re.search(r"cy[-_ ]?(\d{4}|\d{2})(?!\d)", name)
        if not m:
            continue
        y = int(m.group(1))
        y = y + 2000 if y < 100 else y
        prelim = "prelim" in name
        url = href if href.startswith("http") else base + href
        if y not in out or (out[y][0] and not prelim):
            out[y] = (prelim, url)
    return {y: u for y, (_, u) in out.items()}


def read_cargo(data: bytes, year: int) -> pd.DataFrame:
    """Rows of (locid, state, airport, landed_lbs) for one calendar year from an FAA cargo workbook."""
    raw = pd.read_excel(io.BytesIO(data), header=None, dtype=str)
    hdr_row = next(i for i in range(min(len(raw), 15))
                   if any(str(v).strip().lower() == "locid" for v in raw.iloc[i].tolist()))
    df = raw.iloc[hdr_row + 1:].copy()
    df.columns = [re.sub(r"\s+", " ", str(c)).strip() for c in raw.iloc[hdr_row].tolist()]
    landed = [c for c in df.columns if "landed" in c.lower()]
    yy = str(year)[2:]
    pick = next((c for c in landed if re.search(rf"\b(?:CY\s*)?(?:{year}|{yy})\b", c, flags=re.I)), landed[0] if landed else None)
    if pick is None:
        raise ValueError("no landed weight column")
    name_col = next((c for c in df.columns if "airport" in c.lower() and "name" in c.lower()), None)
    out = pd.DataFrame({"locid": df["Locid"].astype(str).str.strip().str.upper(),
                        "state": df.get("ST", pd.Series(index=df.index, dtype=str)),
                        "airport": df[name_col] if name_col else "",
                        "landed_lbs": pd.to_numeric(df[pick].astype(str).str.replace(",", ""), errors="coerce")})
    return out[out["locid"].str.fullmatch(r"[A-Z0-9]{3,4}") & out["landed_lbs"].gt(0)]


class FaaCargoLoader(Loader):
    source_id = "faa_cargo"

    def fetch(self) -> list[RawFile]:
        links: dict[int, str] = {}
        for page in PAGES:
            try:
                for y, u in cargo_links(self.get(page).text).items():
                    links.setdefault(y, u)
            except Exception:  # noqa: BLE001  (the previous-years page is optional)
                continue
        out = []
        for y in sorted(links):
            if y < FIRST_YEAR:
                continue
            r = self.get(links[y])
            out.append(RawFile(dataset=f"cy{y}", data=r.content, ext="xlsx", url=links[y]))
        return out

    def locate(self, ids: list[str]) -> pd.DataFrame:
        rows = []
        for i in range(0, len(ids), 100):
            chunk = ",".join(f"'{x}'" for x in ids[i:i + 100] if re.fullmatch(r"[A-Z0-9]{3,4}", x))
            r = self.get(AIRPORTS, where=f"ARPT_ID IN ({chunk})", outFields="ARPT_ID,LAT_DECIMAL,LONG_DECIMAL",
                         returnGeometry="false", f="json", resultRecordCount=2000)
            for f in r.json().get("features", []):
                a = f["attributes"]
                rows.append((a["ARPT_ID"], a["LAT_DECIMAL"], a["LONG_DECIMAL"]))
        return pd.DataFrame(rows, columns=["locid", "lat", "lon"]).dropna().drop_duplicates("locid")

    def counties(self, pts: pd.DataFrame) -> dict[str, str]:
        if not self.ctx or pts.empty:
            return {}
        with self.ctx.conn.cursor() as cur:
            cur.execute("""
                select p.id, g.geo_id
                from unnest(%s::text[], %s::float8[], %s::float8[]) as p(id, lat, lon)
                join core.geography g on g.level = 'county' and g.geom is not null
                     and st_intersects(g.geom, st_setsrid(st_makepoint(p.lon, p.lat), 4326))""",
                        (pts["locid"].tolist(), pts["lat"].astype(float).tolist(), pts["lon"].astype(float).tolist()))
            return dict(cur.fetchall())

    def parse(self, raw: RawFile) -> Parsed:
        year = int(raw.dataset[2:])
        df = read_cargo(raw.data, year)
        where = self.counties(self.locate(sorted(df["locid"].unique()))) if self.ctx else {}
        df["geo_id"] = df["locid"].map(where)
        placed = df[df["geo_id"].notna()]
        g = placed.groupby("geo_id")["landed_lbs"].sum()
        obs = pd.DataFrame({"metric_id": METRIC, "geo_id": g.index, "period": date(year, 1, 1),
                            "value": (g.values * LB_TO_T).round(0), "moe": None})
        obs = self.keep_declared_levels(obs.reset_index(drop=True))
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=50, min_places={"county": 50}, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        total = float(df["landed_lbs"].sum()) or 1.0
        p.notes = {"year": year, "airports": int(len(df)), "airports_placed": int(len(placed)),
                   "landed_weight_share_placed": round(float(placed["landed_lbs"].sum()) / total, 3),
                   "unplaced": json.dumps(sorted(df.loc[df["geo_id"].isna(), "locid"].tolist())[:20])}
        return p
