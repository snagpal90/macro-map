"""Points of interest for the Sites tab, from Overture Maps places (open data, monthly releases).

Overture publishes every place on earth as GeoParquet files on a public S3 bucket. We read only the US parts:
each file is split into row groups with a bounding box, so row groups that don't touch the US are skipped
without being downloaded, and only eight small columns are read from the rest (a few hundred MB per release).

Each place is sorted into one of the categories below, or dropped. Airports come from OurAirports (see AIRPORTS). The deal sheet counts each category within
3, 5 and 10 miles of an address and lists the nearest few by name. Closed places and low-confidence matches are
dropped. Restaurants and coffee shops are only counted, so their names aren't stored.

The archived file is that US, categorised extract (parquet), not Overture's original files, which stay on S3.
"""
from __future__ import annotations

import io
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

BUCKET = "https://overturemaps-us-west-2.s3.amazonaws.com"
LIST = BUCKET + "/?list-type=2&prefix={prefix}&delimiter=/"
COLUMNS = ["names.primary", "brand.names.primary", "taxonomy.primary", "basic_category", "confidence",
           "operating_status", "bbox.xmin", "bbox.ymin", "addresses.list.element.country"]
# lower 48, Alaska, Hawaii (lon_min, lat_min, lon_max, lat_max)
US_BOXES = [(-125.0, 24.3, -66.8, 49.6), (-179.3, 51.0, -129.8, 71.6), (-160.7, 18.8, -154.6, 22.4)]
MIN_ROWS = 300_000    # a US extract smaller than this means the schema or the filter broke

PREMIUM = re.compile(r"whole foods|trader joe|wegmans|sprouts farmers|publix|h-e-b|\bheb\b|central market|harris teeter|"
                     r"the fresh market|erewhon|bristol farms|lazy acres|new seasons|\bpcc\b|mollie stone|gelson|"
                     r"earth fare|natural grocers|fairway market|eataly", re.I)
BIGBOX = [("Target", re.compile(r"^target( store)?$", re.I)),
          ("Walmart", re.compile(r"^walmart( supercenter| neighborhood market| store)?$", re.I)),
          ("Costco", re.compile(r"^costco( wholesale)?$", re.I)),
          ("Sam's Club", re.compile(r"^sam'?s club$", re.I)),
          ("BJ's", re.compile(r"^bj'?s wholesale( club)?$", re.I)),
          ("Home Depot", re.compile(r"^(the )?home depot$", re.I)),
          ("Lowe's", re.compile(r"^lowe'?s( home improvement)?$", re.I)),
          ("Best Buy", re.compile(r"^best buy$", re.I))]
# Overture's airport records are noisy (gates, shops and canoe clubs tagged as the airport), so airports come from
# OurAirports instead: US airports with scheduled passenger service, large and medium (public domain).
AIRPORTS = "https://raw.githubusercontent.com/davidmegginson/ourairports-data/main/airports.csv"
HOSPITAL = re.compile(r"hospital|medical center|medical centre|health system", re.I)
COLLEGE = re.compile(r"universit|college|institute of technology|polytechnic", re.I)
RAIL = {"train_station", "light_rail_and_subway_station", "metro_station"}
SCHOOLS = {"elementary_school": "elementary", "middle_school": "middle", "high_school": "high"}
DINING = {"restaurant", "casual_eatery", "fast_food_restaurant"}
COFFEE = {"coffee_shop", "cafe"}
NO_NAME = {"dining", "coffee"}
CATEGORIES = ["grocery", "bigbox", "mall", "dining", "coffee", "hospital", "college", "school", "rail", "airport", "park"]


@dataclass
class Place:
    name: str | None
    brand: str | None
    tax: str | None
    basic: str | None
    conf: float


def classify(p: Place) -> tuple[str, str | None] | None:
    """(category, flag) for a place, or None to drop it. flag: premium/chain for grocers, brand for big boxes,
    level for schools."""
    name = (p.name or "").strip()
    tax, basic = p.tax or "", p.basic or ""
    if not name or p.conf < 0.5:
        return None
    for brand, pat in BIGBOX:
        if pat.match(name):
            return "bigbox", brand
    if tax.endswith("grocery_store") or tax == "supermarket":
        label = f"{name} {p.brand or ''}"
        return "grocery", "premium" if PREMIUM.search(label) else ("chain" if p.brand else None)
    if tax == "shopping_mall" and p.conf >= 0.7:
        return "mall", None
    if basic in DINING or tax in DINING:
        return "dining", None
    if basic in COFFEE or tax in COFFEE:
        return "coffee", None
    if (tax == "hospital" and p.conf >= 0.75 and HOSPITAL.search(name)
            and not re.search(r"animal|veterinar|\bpet\b|urgent care", name, re.I)):
        return "hospital", None
    if tax == "college_university" and p.conf >= 0.6 and COLLEGE.search(name):
        return "college", None
    if tax in SCHOOLS:
        return "school", SCHOOLS[tax]
    if tax in RAIL:
        return "rail", None
    if tax == "park" and p.conf >= 0.6:
        return "park", None
    return None


def airports(data: bytes) -> pd.DataFrame:
    """OurAirports CSV -> US commercial airports, flag large/medium, name with its code: 'LaGuardia Airport (LGA)'."""
    a = pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False)
    a = a[(a["iso_country"] == "US") & a["type"].isin(["large_airport", "medium_airport"]) & (a["scheduled_service"] == "yes")]
    name = a["name"] + a["iata_code"].map(lambda c: f" ({c})" if c else "")
    return pd.DataFrame({"cat": "airport", "flag": a["type"].str.replace("_airport", "", regex=False).values,
                         "name": name.values, "conf": 1.0, "lon": pd.to_numeric(a["longitude_deg"]).round(6).values,
                         "lat": pd.to_numeric(a["latitude_deg"]).round(6).values})


def in_us_box(xmin: float, xmax: float, ymin: float, ymax: float) -> bool:
    return any(xmax >= a and xmin <= c and ymax >= b and ymin <= d for a, b, c, d in US_BOXES)


def categorise(t) -> pd.DataFrame:
    """Raw Overture rows (a pyarrow table with COLUMNS) -> kept US places: cat, flag, name, conf, lon, lat."""
    rows = []
    for r in t.to_pylist():
        status = r.get("operating_status")
        if status and status != "open":
            continue
        addrs = r.get("addresses") or []
        countries = {a.get("country") for a in addrs if a}
        bb = r.get("bbox") or {}
        lon, lat = bb.get("xmin"), bb.get("ymin")
        if lon is None or lat is None:
            continue
        if countries and "US" not in countries:
            continue
        if not countries and not in_us_box(lon, lon, lat, lat):
            continue
        brand = ((r.get("brand") or {}).get("names") or {}).get("primary")
        got = classify(Place(name=(r.get("names") or {}).get("primary"), brand=brand,
                             tax=(r.get("taxonomy") or {}).get("primary"), basic=r.get("basic_category"),
                             conf=float(r.get("confidence") or 0)))
        if got:
            cat, flag = got
            rows.append((cat, flag, None if cat in NO_NAME else (r.get("names") or {}).get("primary"),
                         round(float(r.get("confidence") or 0), 2), round(lon, 6), round(lat, 6)))
    return dedupe(pd.DataFrame(rows, columns=["cat", "flag", "name", "conf", "lon", "lat"]))


def dedupe(df: pd.DataFrame) -> pd.DataFrame:
    """Overture often lists one place several times from different sources. Keep the most confident record per
    category and name within about 100 m (malls, colleges and hospitals: about 2 km, since their records scatter
    across a campus)."""
    if df.empty:
        return df
    step = df["cat"].map({"mall": 0.02, "college": 0.02, "hospital": 0.02}).fillna(0.001)
    key = df["name"].fillna("").str.lower().str.replace(r"[^a-z0-9]", "", regex=True).str[:24]
    cell = (df["lon"] / step).round().astype("int64").astype(str) + ":" + (df["lat"] / step).round().astype("int64").astype(str)
    df = df.assign(_k=df["cat"] + "|" + key + "|" + cell).sort_values("conf", ascending=False)
    keep = df["name"].isna() | ~df.duplicated("_k")          # unnamed places (restaurants, cafes) can't be told apart; keep all
    return df[keep].drop(columns="_k").sort_index().reset_index(drop=True)


class OverturePlacesLoader(Loader):
    source_id = "overture_places"
    standalone = True      # writes the place table, not map values
    own_workflow = True    # a full read takes several minutes, so places.yml runs it monthly, not the nightly job

    def _keys(self, prefix: str, tag: str) -> list[str]:
        out, token = [], None
        while True:
            url = LIST.format(prefix=prefix) + (f"&continuation-token={token}" if token else "")
            xml = self.get(url).text
            out += re.findall(rf"<{tag}>([^<]*)</{tag}>", xml)
            m = re.search(r"<NextContinuationToken>([^<]*)</NextContinuationToken>", xml)
            if not m:
                return out
            token = m.group(1)

    def newest_release(self) -> str:
        rel = [p.rstrip("/").split("/")[-1] for p in self._keys("release/", "Prefix") if p.count("/") == 2]
        rel = sorted(r for r in rel if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.\d+", r))
        if not rel:
            raise RuntimeError("no Overture releases listed")
        return rel[-1]

    def _loaded(self, release: str) -> bool:
        if not self.ctx:
            return False
        with self.ctx.conn.cursor() as cur:
            cur.execute("select 1 from core.release where source_id = %s and dataset = %s and status = 'loaded'",
                        (self.source_id, release))
            return cur.fetchone() is not None

    def _read_file(self, key: str):
        import fsspec
        import pyarrow.parquet as pq
        f = fsspec.open(f"{BUCKET}/{key}", "rb", block_size=2 ** 21, cache_type="none").open()
        pf = pq.ParquetFile(f)
        md = pf.metadata
        names = [md.schema.column(i).path for i in range(md.num_columns)]
        ix, iy = names.index("bbox.xmin"), names.index("bbox.ymin")
        groups = []
        for g in range(md.num_row_groups):
            sx, sy = md.row_group(g).column(ix).statistics, md.row_group(g).column(iy).statistics
            if sx is None or sy is None or not sx.has_min_max or in_us_box(sx.min, sx.max, sy.min, sy.max):
                groups.append(g)
        parts = []
        for i in range(0, len(groups), 16):
            parts.append(categorise(pf.read_row_groups(groups[i:i + 16], columns=COLUMNS)))
        parts = [p for p in parts if not p.empty]
        return dedupe(pd.concat(parts, ignore_index=True)) if parts else pd.DataFrame(
            columns=["cat", "flag", "name", "conf", "lon", "lat"])

    def fetch(self) -> list[RawFile]:
        release = self.newest_release()
        if self._loaded(release):
            return []
        keys = [k for k in self._keys(f"release/{release}/theme=places/type=place/", "Key") if k.endswith(".parquet")]
        if not keys:
            raise RuntimeError(f"Overture release {release} lists no place files")
        with ThreadPoolExecutor(max_workers=8) as pool:
            frames = list(pool.map(self._read_file, keys))
        df = dedupe(pd.concat([f for f in frames if not f.empty], ignore_index=True))
        df = pd.concat([df, airports(self.get(AIRPORTS).content)], ignore_index=True)
        buf = io.BytesIO()
        df.to_parquet(buf, index=False)
        return [RawFile(dataset=release, data=buf.getvalue(), ext="parquet",
                        url=f"{BUCKET}/release/{release}/theme=places/type=place/")]

    def parse(self, raw: RawFile) -> Parsed:
        df = pd.read_parquet(io.BytesIO(raw.data))
        if len(df) < MIN_ROWS:
            raise ValueError(f"only {len(df):,} US places kept from Overture {raw.dataset}; the schema may have changed")
        counts = df["cat"].value_counts().to_dict()
        missing = [c for c in CATEGORIES if counts.get(c, 0) == 0]
        if missing:
            raise ValueError(f"no places in categories {missing}; Overture's category names may have changed")
        p = Parsed(obs=pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"]), geos=empty_geos(),
                   expectations=Expectations(min_rows=0))
        p.notes = {"release": raw.dataset, "places": int(len(df)), "by_category": {k: int(v) for k, v in counts.items()}}

        def write(conn) -> int:
            with conn.cursor() as cur:
                cur.execute("""create temp table poi_in (cat text, flag text, name text, conf real,
                               lon double precision, lat double precision) on commit drop""")
                with cur.copy("copy poi_in (cat, flag, name, conf, lon, lat) from stdin") as cp:
                    for r in df.itertuples(index=False):
                        cp.write_row((r.cat, None if pd.isna(r.flag) else r.flag, None if pd.isna(r.name) else r.name,
                                      float(r.conf), float(r.lon), float(r.lat)))
                cur.execute("delete from core.poi")
                cur.execute("""insert into core.poi (cat, flag, name, conf, geom)
                               select cat, flag, name, conf, st_setsrid(st_makepoint(lon, lat), 4326)
                               from poi_in order by cat, lon""")
                cur.execute("analyze core.poi")
            return int(len(df))
        p.write = write
        return p
