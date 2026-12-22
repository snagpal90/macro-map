"""REIT property lists from 10-K Schedule III ("Real Estate and Accumulated Depreciation"), via SEC EDGAR (free).

Every equity REIT's annual report ends with Schedule III: one row per property (or per market, for some large
REITs) with encumbrances (property debt), initial cost (land, buildings), costs capitalized since, gross carrying
amount at year-end, accumulated depreciation, and the year built and/or acquired. Amounts are historical cost, not
value. Each REIT lays the table out differently, so columns are found by their header words and each REIT's parsed
total is checked against the total row in the filing.

Locations: a row's own text (or the section heading above it) is matched to a Census place ("City, ST") to put a
dot on the map; rows that name only a market or state stay in the REIT's table without a dot. Pilot list below;
the full equity REIT list comes later. Results go to core.reit and core.reit_property (no map layers yet).
SEC asks automated clients to identify themselves: uses the SEC_USER_AGENT secret, like sec_cmbs.
"""
from __future__ import annotations

import io
import json
import os
import re
import time
import zipfile
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

VERSION = 5   # bump when parsing changes, so stored filings are parsed again
TICKERS = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
DOC = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"
GAZ = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/{y}_Gazetteer/{y}_Gaz_{kind}_national.zip"
PAUSE = 0.25
# Pilot: one or two per sector, chosen to include both property-by-property and by-market layouts
PILOT = {"TRNO": "Industrial", "PLD": "Industrial", "ESS": "Residential", "FRT": "Retail", "KRC": "Office"}

STATES = {"alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA", "colorado": "CO",
          "connecticut": "CT", "delaware": "DE", "district of columbia": "DC", "florida": "FL", "georgia": "GA",
          "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
          "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD", "massachusetts": "MA",
          "michigan": "MI", "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT",
          "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM",
          "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
          "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
          "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
          "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY", "puerto rico": "PR"}
ABBR = set(STATES.values())
FIELDS = ["encumbrances", "initial_land", "initial_bldg", "gross_land", "gross_bldg", "gross_total", "accum_depr"]


# ---------------------------------------------------------------- HTML tables -> rows
def grid(table) -> list[list[str]]:
    """Cell texts of an lxml <table>, with colspans repeated and rowspans carried down, so headers line up."""
    def span(td, attr):
        try:
            return max(1, min(int(td.get(attr, 1)), 50))
        except ValueError:
            return 1

    rows, pending = [], {}   # pending: column -> [text, rows still to fill]
    for tr in table.iter("tr"):
        row, j = [], 0
        cells = [td for td in tr if td.tag in ("td", "th")]

        def fill():
            nonlocal j
            while j in pending:
                t, left = pending[j]
                row.append(t)
                if left <= 1:
                    del pending[j]
                else:
                    pending[j][1] = left - 1
                j += 1

        for td in cells:
            fill()
            t = re.sub(r"\s+", " ", td.text_content().replace("\xa0", " ")).strip()
            cs, rs = span(td, "colspan"), span(td, "rowspan")
            for _ in range(cs):
                row.append(t)
                if rs > 1:
                    pending[j] = [t, rs - 1]
                j += 1
        fill()
        for k in [k for k in pending if k >= j]:   # rowspans beyond this row's last cell
            while len(row) < k:
                row.append("")
            if len(row) == k:
                t, left = pending[k]
                row.append(t)
                if left <= 1:
                    del pending[k]
                else:
                    pending[k][1] = left - 1
        if any(row):
            rows.append(row)
    w = max((len(r) for r in rows), default=0)
    return [r + [""] * (w - len(r)) for r in rows]


NUM = re.compile(r"^\(?-?\$?\s*[\d,]+(\.\d+)?\)?$")


def num(s: str) -> float | None:
    s = (s or "").strip().replace("$", "").replace(" ", "")
    if s in ("", "—", "–", "-", "--", "—%"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()").replace(",", "")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def is_num(s: str) -> bool:
    return bool(NUM.match((s or "").strip().replace(" ", ""))) or (s or "").strip() in ("—", "–", "-")


def looks_sched3(rows: list[list[str]]) -> bool:
    head = " ".join(" ".join(r) for r in rows[:8]).lower()
    body = " ".join(" ".join(r) for r in rows).lower()
    if "beginning of" in body and "end of" in body and len(rows) < 25:
        return False   # the roll-forward tables that follow the schedule
    numeric = sum(1 for r in rows if sum(is_num(c) and c not in ("—", "–", "-") for c in r) >= 3)
    return "accumulated" in head and ("depreciation" in head) and numeric >= 2 and \
        any(k in head for k in ("initial cost", "encumbrance", "gross amount", "carried", "cost to company"))


def header_rows(rows: list[list[str]]) -> int:
    """Number of header rows: rows before the first one with 3+ numbers."""
    h = next((i for i, r in enumerate(rows) if sum(is_num(c) and c not in ("—", "–", "-", "$") for c in r) >= 3), len(rows))
    while h > 1 and rows[h - 1][0] and not any(c and c != rows[h - 1][0] for c in rows[h - 1][1:]):
        h -= 1   # a section heading just above the first property belongs to the data, not the header
    return h


def label_columns(hdr: list[list[str]], width: int) -> list[str]:
    # title rows that span the whole table ("SCHEDULE III", the company name, the date) say nothing about columns
    def title(h):
        vals = [c for c in h if c]
        if not vals:
            return False
        top = max(vals.count(v) for v in set(vals))
        if top >= 0.5 * len(h):
            return True
        txt = " ".join(dict.fromkeys(vals)).lower()
        return bool(re.search(r"schedule iii|real estate and accumulated depreciation|investment trust|\binc\.?$|\bl\.?p\.?$", txt))
    hdr = [h for h in hdr if not title(h)]
    return [" ".join(dict.fromkeys(h[j] for h in hdr if j < len(h) and h[j])).lower() for j in range(width)]


def find_cols(labels: list[str], data: list[list[str]]) -> dict[str, int]:
    """Field -> column index, by header words; among matches, the column holding the most numbers."""
    def numeric(j):
        return sum(1 for r in data if j < len(r) and num(r[j]) is not None)

    labels = list(labels)
    for j in range(1, len(labels)):   # a label over a "$" cell carries to the unlabeled number cell beside it
        if not labels[j] and labels[j - 1] and numeric(j - 1) == 0:
            labels[j] = labels[j - 1]

    def pick(test, prefer_last=False):
        c = [j for j, l in enumerate(labels) if test(l) and numeric(j) > 0]
        if not c:
            return None
        best = max(numeric(j) for j in c)
        c = [j for j in c if numeric(j) == best]
        return c[-1] if prefer_last else c[0]

    gross = lambda l: any(k in l for k in ("gross", "carried", "close of", "end of", "at december", "at year"))  # noqa: E731
    init = lambda l: any(k in l for k in ("initial", "original", "cost to company")) and not gross(l)  # noqa: E731
    out = {
        "encumbrances": pick(lambda l: "encumbr" in l or ("debt" in l and "accumulated" not in l)),
        "initial_land": pick(lambda l: init(l) and re.search(r"\bland\b", l) and "build" not in l),
        "initial_bldg": pick(lambda l: init(l) and (re.search(r"build", l) or ("improvement" in l and not re.search(r"\bland\b", l)))),
        "gross_land": pick(lambda l: gross(l) and re.search(r"\bland\b", l) and "build" not in l and "total" not in l),
        "gross_bldg": pick(lambda l: gross(l) and (re.search(r"build", l) or ("improvement" in l and not re.search(r"\bland\b", l))) and "total" not in l),
        "gross_total": pick(lambda l: gross(l) and "total" in l and "accumulated" not in l, prefer_last=True),
        "accum_depr": pick(lambda l: "accumulated" in l),
    }
    if out["gross_total"] is None:   # some tables label the gross total just "Total"
        acc = out["accum_depr"] if out["accum_depr"] is not None else len(labels)
        out["gross_total"] = pick(lambda l: "total" in l and "accumulated" not in l and labels.index(l) < acc, prefer_last=True)
    for j, l in enumerate(labels):
        if re.search(r"construct|built|develop|renovat", l) and "year_built" not in out:
            out["year_built"] = j
        if re.search(r"acqui", l) and "initial" not in l and "cost" not in l and "year_acquired" not in out:
            out["year_acquired"] = j
        if re.search(r"location|city|market|address|state\b|region", l) and "location" not in out:
            out["location"] = j
        if re.search(r"property type|type of property|\buse\b|\btype\b", l) and "ptype" not in out:
            out["ptype"] = j
    return {k: v for k, v in out.items() if v is not None}


def year_of(s: str) -> int | None:
    ys = [int(y) for y in re.findall(r"\b(18\d\d|19\d\d|20\d\d)\b", s or "")]
    return ys[0] if ys else None


def first_text(r: list[str]) -> str:
    return next((c for c in r if c and not is_num(c) and c not in ("$", ")", "%")), "")


def parse_schedule(html: bytes) -> tuple[pd.DataFrame, dict]:
    """Property rows from a 10-K's Schedule III, plus notes (units, reported total, columns found)."""
    import lxml.html
    doc = lxml.html.fromstring(html)
    text = re.sub(r"\s+", " ", doc.text_content()).lower()
    i = text.rfind("schedule iii")
    window = text[i:i + 3000] if i >= 0 else ""
    mult = 1000.0 if "thousand" in window else 1e6 if "million" in window else 1.0
    tables = [grid(t) for t in doc.iter("table")]
    picked = [t for t in tables if t and looks_sched3(t)]
    rows_out, group, reported, cols_seen = [], "", None, None
    for t in picked:
        h = header_rows(t)
        data = t[h:]
        labels = label_columns(t[:h], len(t[0]))
        cols = find_cols(labels, data)
        cols_seen = cols_seen or {k: labels[v][:60] for k, v in cols.items()}
        for r in data:
            name = first_text(r)
            nums = {f: num(r[j]) for f, j in cols.items() if f in FIELDS}
            has_nums = sum(v is not None for v in nums.values()) >= 2
            if not has_nums:
                if name and len(name) < 80 and not re.match(r"^\(\w\)|^note|^see ", name, re.I):
                    group = name   # section heading: market, state or property type
                continue
            if not name:
                continue   # unlabeled subtotal rows
            if re.match(r"^(grand )?total", name, re.I) or re.match(r"^subtotal", name, re.I):
                g = nums.get("gross_total")
                if g is not None and (reported is None or g > reported):
                    reported = g
                continue
            rec = {"name": re.sub(r"\s*\(\d+\)$", "", name)[:200], "group_label": group[:120],
                   "location_text": r[cols["location"]][:120] if "location" in cols else "",
                   "property_type": r[cols["ptype"]][:80] if "ptype" in cols else "",
                   "year_built": year_of(r[cols["year_built"]]) if "year_built" in cols else None,
                   "year_acquired": year_of(r[cols["year_acquired"]]) if "year_acquired" in cols else None}
            for f in FIELDS:
                rec[f] = nums[f] * mult if nums.get(f) is not None else None
            rows_out.append(rec)
    df = pd.DataFrame(rows_out)
    dupes = 0
    if len(df):
        key = df["name"].astype(str) + "|" + df["location_text"].astype(str) + "|" + df["gross_total"].astype(str)
        dupes = int(key.duplicated().sum())
        df = df[~key.duplicated()].reset_index(drop=True)
    parsed_total = float(df["gross_total"].sum()) if len(df) and "gross_total" in df else None
    notes = {"tables": len(picked), "rows": len(df), "units": mult, "columns": cols_seen, "duplicates_dropped": dupes,
             "head": [[c[:25] for c in r[:14]] for r in picked[0][:7]] if picked else [],
             "labels": [label_columns(picked[0][:header_rows(picked[0])], len(picked[0][0]))] if picked else [],
             "reported_total": reported * mult if reported is not None else None, "parsed_total": parsed_total}
    if notes["reported_total"] and parsed_total:
        notes["total_match"] = round(parsed_total / notes["reported_total"], 4)
    return df, notes


# ---------------------------------------------------------------- locations
def split_place(s: str) -> tuple[str | None, str | None]:
    """'Los Angeles, CA' / 'Seattle, Washington' / 'Dallas, TX (1)' -> (city, ST); state alone -> (None, ST)."""
    s = re.sub(r"\(\d+\)|\*", "", s or "").strip()
    pm = re.search(r"\(([A-Za-z .]+)\)\s*$", s)
    if pm and (pm.group(1).strip().lower() in STATES or pm.group(1).strip().upper() in ABBR):
        st = pm.group(1).strip()
        return None, (st.upper() if st.upper() in ABBR else STATES[st.lower()])
    m = re.search(r"([A-Za-z][A-Za-z .'\-]+?),\s*([A-Za-z][A-Za-z .]+?)\s*$", s)
    if m:
        st = m.group(2).strip()
        st = st.upper() if st.upper() in ABBR else STATES.get(st.lower())
        if st:
            city = re.sub(r"^.*\b(in|at)\s+", "", m.group(1)).strip()
            return city, st
    low = s.lower().strip()
    if low in STATES:
        return None, STATES[low]
    if s.strip().upper() in ABBR:
        return None, s.strip().upper()
    return None, None


def norm_place(name: str) -> str:
    n = name.lower().replace("saint ", "st. ").replace("st ", "st. ")
    n = re.sub(r"\s+(city|town|village|borough|cdp|township|municipality|charter township|city and borough|"
               r"unified government.*|consolidated government.*|metropolitan government.*|urban county)$", "", n)
    return re.sub(r"[^a-z. ]", "", n).strip()


class SecReitSched3Loader(Loader):
    source_id = "sec_reit_sched3"
    http_retries = 0   # sec() paces and repeats its own calls
    standalone = True

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        ua = os.environ.get("SEC_USER_AGENT", "").strip()
        self.ua = {"User-Agent": ua, "Accept-Encoding": "gzip, deflate"} if "@" in ua else None
        self._gaz: dict | None = None

    def sec(self, url: str):
        time.sleep(PAUSE)
        for attempt in range(3):
            r = self.http.get(url, headers=self.ua, timeout=120)
            if r.status_code in (429, 503):
                time.sleep(5 * (attempt + 1))
                continue
            return r
        return r

    def fetch(self) -> list[RawFile]:
        if not self.ua:
            print("::warning::sec_reit_sched3: SEC_USER_AGENT secret not set; skipped")
            return []
        tick = {v["ticker"].upper(): (int(v["cik_str"]), v["title"]) for v in self.sec(TICKERS).json().values()}
        out = []
        for t, sector in PILOT.items():
            if t not in tick:
                print(f"::warning::sec_reit_sched3: {t} not in SEC ticker list")
                continue
            cik, title = tick[t]
            sub = self.sec(SUBMISSIONS.format(cik=cik)).json()
            rec = sub.get("filings", {}).get("recent", {})
            idx = next((i for i, f in enumerate(rec.get("form", [])) if f == "10-K"), None)
            if idx is None:
                continue
            acc, docname, filed = rec["accessionNumber"][idx], rec["primaryDocument"][idx], rec["filingDate"][idx]
            url = DOC.format(cik=cik, acc=acc.replace("-", ""), doc=docname)
            html = self.sec(url).content
            meta = {"ticker": t, "cik": cik, "name": sub.get("name") or title, "sector": sector, "accession": acc,
                    "filed": filed, "url": url, "v": VERSION}
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("meta.json", json.dumps(meta))
                z.writestr("10k.html", html)
            out.append(RawFile(dataset=t, data=buf.getvalue(), ext="zip", url=url))
        return out

    def gazetteer(self) -> dict[tuple[str, str], tuple[float, float]]:
        """(normalized place name, ST) -> (lat, lon), from Census places plus county subdivisions (townships)."""
        if self._gaz is not None:
            return self._gaz
        gaz: dict = {}
        for kind in ("cousubs", "place"):   # places win where both exist
            for y in (date.today().year - 1, date.today().year - 2, date.today().year - 3):
                try:
                    r = self.http.get(GAZ.format(y=y, kind=kind), timeout=120)
                    if not r.ok:
                        continue
                    z = zipfile.ZipFile(io.BytesIO(r.content))
                    df = pd.read_csv(z.open(z.namelist()[0]), sep="\t", dtype=str, encoding="latin-1")
                    df.columns = [c.strip() for c in df.columns]
                    for row in df[["USPS", "NAME", "INTPTLAT", "INTPTLONG"]].itertuples(index=False):
                        gaz[(norm_place(row.NAME), row.USPS)] = (float(row.INTPTLAT), float(row.INTPTLONG))
                    break
                except Exception:  # noqa: BLE001
                    continue
        self._gaz = gaz
        return gaz

    def locate(self, df: pd.DataFrame) -> pd.DataFrame:
        gaz = self.gazetteer() if len(df) else {}
        lat, lon, city, st, prec = [], [], [], [], []
        for r in df.itertuples(index=False):
            hit = None
            for src in (r.location_text, r.name, r.group_label):
                c, s = split_place(src)
                if c and s and (norm_place(c), s) in gaz:
                    hit = (c, s, *gaz[(norm_place(c), s)], "city")
                    break
                if s and not hit:
                    hit = (None, s, None, None, "state")
            hit = hit or (None, None, None, None, "none")
            city.append(hit[0]); st.append(hit[1]); lat.append(hit[2]); lon.append(hit[3]); prec.append(hit[4])  # noqa: E702
        return df.assign(city=city, state=st, lat=lat, lon=lon, precision=prec)

    def metros(self, df: pd.DataFrame) -> pd.DataFrame:
        """Rows with no city or state: match a market name to a metro (largest one whose name starts with it)."""
        if not self.ctx or not len(df):
            return df
        todo = df[(df["precision"] == "none") & df["name"].str.len().between(3, 40)]
        if todo.empty:
            return df
        names = [re.split(r"[/,\-(]", n)[0].strip() for n in todo["name"]]
        with self.ctx.conn.cursor() as cur:
            cur.execute("""
                select q.i, m.geo_id, m.name, st_y(st_centroid(m.geom)), st_x(st_centroid(m.geom))
                from unnest(%s::int[], %s::text[]) as q(i, n)
                cross join lateral (
                    select g.geo_id, g.name, g.geom from core.geography g
                    left join core.observation o on o.geo_key = g.geo_key
                         and o.metric_key = (select metric_key from core.metric where metric_id = 'acs_pop')
                    where g.level = 'cbsa' and g.geom is not null and length(q.n) >= 3
                      and (g.name ilike q.n || '-%%' or g.name ilike q.n || ',%%' or g.name ilike '%%-' || q.n || '-%%')
                    group by g.geo_id, g.name, g.geom order by max(o.value) desc nulls last limit 1) m""",
                        (todo.index.tolist(), names))
            hits = {i: (gid, nm, lat, lon) for i, gid, nm, lat, lon in cur.fetchall()}
        df = df.copy()
        for i, (gid, nm, lat, lon) in hits.items():
            df.loc[i, ["lat", "lon", "precision", "city"]] = [lat, lon, "metro", nm.split(",")[0]]
            df.loc[i, "state"] = (nm.split(",")[1].strip()[:2] if "," in nm else None)
        return df

    def counties(self, df: pd.DataFrame) -> list[str | None]:
        pts = df[df["lat"].notna()]
        if not self.ctx or pts.empty:
            return [None] * len(df)
        with self.ctx.conn.cursor() as cur:
            cur.execute("""
                select p.i, g.geo_id
                from unnest(%s::int[], %s::float8[], %s::float8[]) as p(i, lat, lon)
                join core.geography g on g.level = 'county' and g.geom is not null
                     and st_intersects(g.geom, st_setsrid(st_makepoint(p.lon, p.lat), 4326))""",
                        (pts.index.tolist(), pts["lat"].tolist(), pts["lon"].tolist()))
            m = dict(cur.fetchall())
        return [m.get(i) for i in df.index]

    def parse(self, raw: RawFile) -> Parsed:
        z = zipfile.ZipFile(io.BytesIO(raw.data))
        meta = json.loads(z.read("meta.json"))
        df, notes = parse_schedule(z.read("10k.html"))
        if len(df):
            df = self.metros(self.locate(df.reset_index(drop=True)))
            df["county_geo"] = self.counties(df)
        notes.update({"ticker": meta["ticker"], "filed": meta["filed"],
                      "located_city": int((df["precision"] == "city").sum()) if len(df) else 0,
                      "located_metro": int((df["precision"] == "metro").sum()) if len(df) else 0,
                      "sample": df.head(3)[["name", "group_label", "location_text", "gross_total"]].to_dict("records") if len(df) else []})
        p = Parsed(obs=pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"]), geos=empty_geos(),
                   expectations=Expectations(min_rows=0))
        p.notes = {k: (json.dumps(v, default=str) if isinstance(v, (dict, list)) else v) for k, v in notes.items()}
        if not len(df):
            raise ValueError(f"{meta['ticker']}: no Schedule III rows found ({notes['tables']} tables matched)")

        def write(conn) -> int:
            with conn.cursor() as cur:
                cur.execute("""insert into core.reit (ticker, cik, name, sector, accession, filed, url, units, properties,
                                   located, reported_total, parsed_total, columns, updated_at)
                               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())
                               on conflict (ticker) do update set cik = excluded.cik, name = excluded.name,
                                   sector = excluded.sector, accession = excluded.accession, filed = excluded.filed,
                                   url = excluded.url, units = excluded.units, properties = excluded.properties,
                                   located = excluded.located, reported_total = excluded.reported_total,
                                   parsed_total = excluded.parsed_total, columns = excluded.columns, updated_at = now()""",
                            (meta["ticker"], meta["cik"], meta["name"], meta["sector"], meta["accession"], meta["filed"],
                             meta["url"], notes["units"], len(df), int(df["lat"].notna().sum()), notes["reported_total"],
                             notes["parsed_total"], json.dumps(notes["columns"])))
                cur.execute("delete from core.reit_property where ticker = %s", (meta["ticker"],))
                cols = ["name", "group_label", "location_text", "property_type", "city", "state", "lat", "lon",
                        "precision", "county_geo", *FIELDS, "year_built", "year_acquired"]
                with cur.copy(f"copy core.reit_property (ticker, idx, {', '.join(cols)}) from stdin") as cp:
                    for i, r in enumerate(df[cols].itertuples(index=False)):
                        vals = [None if v is None or v is pd.NA or (isinstance(v, float) and pd.isna(v)) else v for v in r]
                        vals[-2:] = [int(v) if v is not None else None for v in vals[-2:]]   # years
                        cp.write_row((meta["ticker"], i, *vals))
            return len(df)
        p.write = write
        return p
