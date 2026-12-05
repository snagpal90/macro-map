"""Berkeley Lab "Queued Up": every power project that has asked to connect to the US grid (ISOs plus ~50
non-ISO utilities), with queue date, status, withdrawal and in-service dates, county, fuel and MW.
Released once a year (data through the prior year-end). CC BY 4.0: Lawrence Berkeley National Laboratory
and GridTracker.

From the project list we rebuild a year-end snapshot for each year since 2014:
  active      queued on or before year-end, not yet withdrawn and not yet in service
  withdrawn % share of MW that entered the queue since 2010 and later withdrew (through that year-end)
Projects spanning several counties are split evenly across them.
"""
from __future__ import annotations

import io
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos
from .defense import STATE_FIPS

LANDING = "https://emp.lbl.gov/queues"
PAGE = "https://eta-publications.lbl.gov/publications/us-interconnection-queue-data-0"
FALLBACK = "https://eta-publications.lbl.gov/sites/default/files/2026-05/lbnl_ix_queue_data_file_thru2025.xlsx"
LINK = re.compile(r"""href=["']([^"']*lbnl_ix_queue_data_file_thru(\d{4})\.xlsx)["']""", re.I)
FIRST_YEAR = 2014
GAS = re.compile(r"gas", re.I)
STORAGE = re.compile(r"batt|storage", re.I)
SUFFIX = re.compile(r"\s+(county|parish|borough|census area|city and borough|municipality)$", re.I)


def norm(name: str) -> str:
    s = str(name or "").strip().lower().replace("saint ", "st. ").replace("st ", "st. ")
    s = SUFFIX.sub("", s)
    return re.sub(r"[^a-z0-9.]+", " ", s).strip()


def pick(df: pd.DataFrame, *cands: str) -> str | None:
    low = {c.lower().strip(): c for c in df.columns}
    for c in cands:
        if c in low:
            return low[c]
    return None


def to_date(s: pd.Series) -> pd.Series:
    num = pd.to_numeric(s, errors="coerce")
    d = pd.to_datetime(s, errors="coerce")
    # Excel serial numbers
    serial = pd.to_datetime(num, unit="D", origin="1899-12-30", errors="coerce")
    return d.where(d.notna() & (num.isna() | (num > 3000000)), serial)


class LbnlQueuesLoader(Loader):
    source_id = "lbnl_queues"

    def find_file(self) -> str:
        """Newest data file linked from Berkeley Lab's queues page or the publication pages it links to.
        Each edition gets a new publication page, so we follow the links rather than hard-coding one."""
        pages, found = [LANDING, PAGE], {}
        seen = set()
        while pages:
            url = pages.pop(0)
            if url in seen or len(seen) > 12:
                continue
            seen.add(url)
            try:
                html = self.get(url).text
            except Exception as e:   # noqa: BLE001 - a dead link shouldn't stop the search
                print(f"::warning::Queued Up: couldn't read {url} ({e})")
                continue
            for href, year in LINK.findall(html):
                found[int(year)] = href if href.startswith("http") else "https://eta-publications.lbl.gov" + href
            for href in re.findall(r"""href=["']([^"']*publications/[^"']*queue[^"']*)["']""", html, re.I):
                pages.append(href if href.startswith("http") else
                             ("https://emp.lbl.gov" if "emp.lbl.gov" in url else "https://eta-publications.lbl.gov") + href)
        return found[max(found)] if found else FALLBACK

    def fetch(self) -> list[RawFile]:
        url = self.find_file()
        r = self.http.get(url, timeout=300)
        r.raise_for_status()
        if r.content[:2] != b"PK":
            raise RuntimeError(f"{url} is not an xlsx ({r.headers.get('content-type')})")
        thru = re.search(r"thru(\d{4})", url)
        return [RawFile(dataset=f"thru{thru.group(1) if thru else 'latest'}", data=r.content, ext="xlsx", url=url)]

    def county_lookup(self) -> dict[tuple[str, str], str]:
        """(state fips, normalized county name) -> county geo_id"""
        if not self.ctx:
            return {}
        with self.ctx.conn.cursor() as cur:
            cur.execute("select geo_id, name, state_fips from core.geography where level = 'county'")
            out = {}
            for gid, name, st in cur.fetchall():
                out[(st, norm(str(name).split(",")[0]))] = gid
            return out

    def projects(self, data: bytes) -> tuple[pd.DataFrame, dict]:
        book = pd.read_excel(io.BytesIO(data), sheet_name=None, header=None, dtype=str)
        best = None
        for name, raw in book.items():
            for i in range(min(15, len(raw))):
                vals = raw.iloc[i].astype(str).str.strip().str.lower()
                if (vals == "q_status").any() or (vals == "q_id").any():
                    if best is None or len(raw) > len(best[1]):
                        best = (name, raw, i)
                    break
        if best is None:
            raise RuntimeError(f"no project sheet found; sheets: {list(book)[:40]}")
        name, raw, hdr = best
        df = raw.iloc[hdr + 1:].copy()
        df.columns = [str(c).strip() for c in raw.iloc[hdr]]
        df = df.dropna(how="all")
        return df, {"sheet": name, "columns": list(df.columns)[:80]}

    def parse(self, raw: RawFile) -> Parsed:
        df, notes = self.projects(raw.data)
        c_status = pick(df, "q_status", "status")
        c_qdate = pick(df, "q_date", "queue_date")
        c_wd = pick(df, "wd_date", "withdrawal_date")
        c_on = pick(df, "on_date", "cod_date", "operational_date")
        c_state = pick(df, "state")
        c_type = pick(df, "type_clean", "type", "type1")
        c_mw = pick(df, "mw_1", "mw1", "mw", "capacity_mw")
        c_mw_extra = [c for c in (pick(df, "mw_2", "mw2"), pick(df, "mw_3", "mw3")) if c]
        c_fips = pick(df, "fips_code", "fips_codes", "fips", "county_fips")
        c_counties = [c for c in (pick(df, "county_1", "county"), pick(df, "county_2"), pick(df, "county_3")) if c]
        missing = [k for k, v in {"status": c_status, "q_date": c_qdate, "state": c_state, "mw": c_mw}.items() if not v]
        if missing:
            raise RuntimeError(f"Queued Up columns changed; missing {missing}. Columns: {notes['columns']}")

        p = pd.DataFrame({
            "status": df[c_status].astype(str).str.strip().str.lower(),
            "q": to_date(df[c_qdate]),
            "wd": to_date(df[c_wd]) if c_wd else pd.NaT,
            "on": to_date(df[c_on]) if c_on else pd.NaT,
            "state": df[c_state].astype(str).str.strip().str.upper(),
            "type": df[c_type].astype(str) if c_type else "",
            "mw": pd.to_numeric(df[c_mw], errors="coerce").fillna(0)
                  + sum(pd.to_numeric(df[c], errors="coerce").fillna(0) for c in c_mw_extra),
        })
        # counties: prefer FIPS codes, else names matched within the state
        lookup = None
        geo_lists = []
        for i, row in df.iterrows():
            ids = []
            if c_fips and isinstance(row[c_fips], str):
                ids = [f"county:{f.zfill(5)}" for f in re.findall(r"\d{4,5}", row[c_fips])]
            if not ids and c_counties:
                if lookup is None:
                    lookup = self.county_lookup()
                st = STATE_FIPS.get(str(row[c_state]).strip().upper())
                for c in c_counties:
                    v = row[c]
                    if isinstance(v, str) and v.strip() and st:
                        for part in re.split(r"[,/;&]| and ", v):
                            gid = lookup.get((st, norm(part)))
                            if gid:
                                ids.append(gid)
            geo_lists.append(sorted(set(ids)))
        p["geos"] = geo_lists
        p = p[(p["mw"] > 0) & p["q"].notna()]
        notes["projects"] = int(len(p))
        notes["placed_in_county_share"] = round(float((p["geos"].str.len() > 0).mean()), 4) if len(p) else 0
        # withdrawn projects without a withdrawal date: treat as withdrawn at their queue date's year-end + 2
        wd_status = p["status"].str.startswith("withdr")
        p.loc[wd_status & p["wd"].isna(), "wd"] = p.loc[wd_status & p["wd"].isna(), "q"] + pd.DateOffset(years=2)
        op_status = p["status"].str.startswith("operat")
        p.loc[op_status & p["on"].isna(), "on"] = p.loc[op_status & p["on"].isna(), "q"] + pd.DateOffset(years=4)

        x = p[p["geos"].str.len() > 0].copy()
        x["share"] = x["mw"] / x["geos"].str.len()
        x = x.explode("geos").rename(columns={"geos": "geo_id"})
        last_year = int(raw.dataset[4:]) if raw.dataset[4:].isdigit() else date.today().year - 1
        frames = []
        for y in range(FIRST_YEAR, last_year + 1):
            end = pd.Timestamp(y, 12, 31)
            active = x[(x["q"] <= end) & ~(x["wd"] <= end) & ~(x["on"] <= end)]
            period = date(y, 12, 1)
            for mid, sub in (("ix_active_mw", active),
                             ("ix_active_gas_mw", active[active["type"].str.contains(GAS)]),
                             ("ix_active_storage_mw", active[active["type"].str.contains(STORAGE)])):
                if mid in self.metrics:
                    s = sub.groupby("geo_id")["share"].sum()
                    frames.append(pd.DataFrame({"metric_id": mid, "geo_id": s.index, "period": period,
                                                "value": s.values.round(1), "moe": None}))
            if "ix_withdrawn_pct" in self.metrics:
                entered = x[(x["q"] >= pd.Timestamp(2010, 1, 1)) & (x["q"] <= end)]
                tot = entered.groupby("geo_id")["share"].sum()
                wd = entered[entered["wd"] <= end].groupby("geo_id")["share"].sum().reindex(tot.index, fill_value=0)
                ok = tot >= 100   # at least 100 MW requested, so one project doesn't make it 0% or 100%
                pct = (100 * wd[ok] / tot[ok]).round(1)
                frames.append(pd.DataFrame({"metric_id": "ix_withdrawn_pct", "geo_id": pct.index, "period": period,
                                            "value": pct.values, "moe": None}))
        obs = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        obs = self.keep_declared_levels(obs) if len(obs) else obs
        out = Parsed(obs=obs, geos=empty_geos(),
                     expectations=Expectations(min_rows=1000, min_places={"county": 800}, max_null_share=0.0,
                                               revision_tolerance=0.5, max_big_revision_share=0.6))
        out.notes = notes
        return out
