"""Interconnection queues straight from the grid operators, via the open-source gridstatus library.

ERCOT (Texas), MISO (Midwest), SPP (Plains), CAISO (California), NYISO, ISO-NE and, with a free PJM API key,
PJM (Mid-Atlantic, incl. Northern Virginia). Each publishes its queue monthly or faster; Berkeley Lab's national
file (lbnl_queues) is annual but also covers utilities outside these markets (Southeast, much of the West).

Per county, once a month:
  isoq_active_mw          MW of projects still active in the queue now
  isoq_active_gas_mw      ... of which gas
  isoq_active_storage_mw  ... of which batteries / storage
  isoq_new_mw_12m         MW of new requests filed in the 12 months to that month (rebuilt back to 2022 from
                          queue dates, so it shows momentum: who is suddenly getting a wave of new requests)
Projects listed in several counties are split evenly between them.
"""
from __future__ import annotations

import gzip
import io
import os
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos
from .defense import STATE_FIPS
from .lbnl_queues import GAS, STORAGE, norm

ISOS = ["Ercot", "MISO", "SPP", "CAISO", "NYISO", "ISONE", "PJM"]
COLS = ["Queue ID", "County", "State", "Generation Type", "Capacity (MW)", "Summer Capacity (MW)", "Queue Date",
        "Status"]
NEW_FROM = date(2022, 1, 1)
STATE_NAMES = {  # some operators spell states out
    "TEXAS": "TX", "CALIFORNIA": "CA", "NEW YORK": "NY", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA",
    "MINNESOTA": "MN", "MICHIGAN": "MI", "WISCONSIN": "WI", "MISSOURI": "MO", "LOUISIANA": "LA", "ARKANSAS": "AR",
    "MISSISSIPPI": "MS", "KANSAS": "KS", "OKLAHOMA": "OK", "NEBRASKA": "NE", "NORTH DAKOTA": "ND",
    "SOUTH DAKOTA": "SD", "MONTANA": "MT", "NEW MEXICO": "NM", "KENTUCKY": "KY", "PENNSYLVANIA": "PA",
    "NEW JERSEY": "NJ", "MARYLAND": "MD", "VIRGINIA": "VA", "WEST VIRGINIA": "WV", "OHIO": "OH", "DELAWARE": "DE",
    "NORTH CAROLINA": "NC", "TENNESSEE": "TN", "MAINE": "ME", "MASSACHUSETTS": "MA", "CONNECTICUT": "CT",
    "NEW HAMPSHIRE": "NH", "VERMONT": "VT", "RHODE ISLAND": "RI", "DISTRICT OF COLUMBIA": "DC", "NEVADA": "NV",
    "ARIZONA": "AZ", "OREGON": "OR", "WYOMING": "WY",
}


class IsoQueuesLoader(Loader):
    source_id = "iso_queues"

    def fetch(self) -> list[RawFile]:
        month = date.today().replace(day=1)
        wanted = {n for n in ISOS if n != "PJM" or os.environ.get("PJM_API_KEY")}
        again, had = False, None
        if self.ctx and month in self.ctx.existing_periods(["isoq_active_mw"]):
            had = self.loaded_operators(f"{month:%Y-%m}")
            if had is not None and not wanted - had:
                print(f"  iso_queues: {month:%Y-%m} snapshot already loaded")
                return []
            again = True
            # an operator didn't answer when this month was read: try again until it does
            print(f"  iso_queues: {month:%Y-%m} snapshot is missing {', '.join(sorted(wanted - had)) if had else 'operators'}; reading again")
        import gridstatus   # imported here so the rest of the pipeline doesn't need it

        frames, got = [], []
        for name in ISOS:
            if name not in wanted:
                print("  iso_queues: PJM skipped (no PJM_API_KEY secret yet)")
                continue
            try:
                q = getattr(gridstatus, name)().get_interconnection_queue()
                q = q[[c for c in COLS if c in q.columns]].copy()
                q["iso"] = name
                frames.append(q)
                got.append(f"{name}={len(q)}")
            except Exception as e:  # noqa: BLE001  one operator failing shouldn't block the others
                print(f"::warning::iso_queues: {name} failed ({type(e).__name__}: {str(e)[:200]})")
        if not frames:
            return []
        print(f"  iso_queues: {', '.join(got)}")
        now = {g.split("=")[0] for g in got}
        if again and not (now > had if had is not None else now >= wanted):
            print("  iso_queues: no more complete than the snapshot already loaded; keeping that one")
            return []
        df = pd.concat(frames, ignore_index=True)
        return [RawFile(dataset=f"{month:%Y-%m}", data=gzip.compress(df.to_csv(index=False).encode()), ext="csv.gz",
                        url="gridstatus " + ",".join(got))]

    def loaded_operators(self, dataset: str) -> set[str] | None:
        """Operators in this month's newest loaded snapshot; None if it was loaded before we kept track."""
        with self.ctx.conn.cursor() as cur:
            cur.execute("""select checks->'notes'->'operators' from core.release
                           where source_id = %s and dataset = %s and status = 'loaded'
                           order by release_id desc limit 1""", (self.source_id, dataset))
            row = cur.fetchone()
        return set(row[0]) if row and row[0] else None

    def county_lookup(self) -> dict[tuple[str, str], str]:
        if not self.ctx:
            return {}
        with self.ctx.conn.cursor() as cur:
            cur.execute("select geo_id, name, state_fips from core.geography where level = 'county'")
            return {(st, norm(str(n).split(",")[0])): gid for gid, n, st in cur.fetchall()}

    def place(self, df: pd.DataFrame, lookup: dict) -> list[list[str]]:
        out = []
        for county, state in zip(df["County"].fillna(""), df["State"].fillna("")):
            st_raw = str(state).strip().upper()
            st = STATE_FIPS.get(STATE_NAMES.get(st_raw, st_raw[:2]))
            ids = []
            if st and str(county).strip():
                for part in re.split(r"[,/;&]| and ", str(county)):
                    gid = lookup.get((st, norm(part)))
                    if gid:
                        ids.append(gid)
            out.append(sorted(set(ids)))
        return out

    def parse(self, raw: RawFile, lookup: dict | None = None) -> Parsed:
        df = pd.read_csv(io.BytesIO(gzip.decompress(raw.data)), dtype=str)
        month = date(int(raw.dataset[:4]), int(raw.dataset[5:7]), 1)
        mw = pd.to_numeric(df.get("Capacity (MW)"), errors="coerce")
        if "Summer Capacity (MW)" in df:
            mw = mw.fillna(pd.to_numeric(df["Summer Capacity (MW)"], errors="coerce"))
        df["mw"] = mw.fillna(0)
        df["q"] = pd.to_datetime(df.get("Queue Date"), errors="coerce", utc=True).dt.tz_localize(None)
        df["status"] = df["Status"].fillna("").str.strip().str.lower()
        df["type"] = df.get("Generation Type", pd.Series("", index=df.index)).fillna("").astype(str)
        df = df[(df["mw"] > 0) & (df["mw"] < 20000)].drop_duplicates(["iso", "Queue ID"])
        df["geos"] = self.place(df, lookup if lookup is not None else self.county_lookup())
        placed = df[df["geos"].str.len() > 0].copy()
        placed["share"] = placed["mw"] / placed["geos"].str.len()
        x = placed.explode("geos").rename(columns={"geos": "geo_id"})

        frames = []
        active = x[x["status"] == "active"]
        for mid, sub in (("isoq_active_mw", active),
                         ("isoq_active_gas_mw", active[active["type"].str.contains(GAS)]),
                         ("isoq_active_storage_mw", active[active["type"].str.contains(STORAGE)])):
            if mid in self.metrics:
                s = sub.groupby("geo_id")["share"].sum()
                frames.append(pd.DataFrame({"metric_id": mid, "geo_id": s.index, "period": month,
                                            "value": s.values.round(1), "moe": None}))
        if "isoq_new_mw_12m" in self.metrics:
            dated = x[x["q"].notna()]
            m = NEW_FROM
            while m <= month:
                end = pd.Timestamp(m) + pd.offsets.MonthBegin(1)
                win = dated[(dated["q"] >= end - pd.DateOffset(years=1)) & (dated["q"] < end)]
                s = win.groupby("geo_id")["share"].sum()
                frames.append(pd.DataFrame({"metric_id": "isoq_new_mw_12m", "geo_id": s.index, "period": m,
                                            "value": s.values.round(1), "moe": None}))
                m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
        obs = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(
            columns=["metric_id", "geo_id", "period", "value", "moe"])
        obs = self.keep_declared_levels(obs) if len(obs) else obs
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=200, min_places={"county": 200}, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        p.notes = {"operators": sorted(df["iso"].unique()), "projects": int(len(df)), "by_operator": df["iso"].value_counts().to_dict(),
                   "placed_in_county_share": round(float((df["geos"].str.len() > 0).mean()), 4) if len(df) else 0,
                   "active_projects": int((df["status"] == "active").sum())}
        return p
