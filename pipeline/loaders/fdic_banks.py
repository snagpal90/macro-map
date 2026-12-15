"""FDIC call report data: every insured bank's multifamily loan book, delinquency, charge-offs and capital,
scored for multifamily distress. Feeds the Banks tab (core.bank, core.bank_mf_trend), not map layers.

New call report quarters post about 8 weeks after quarter-end (Feb, May, Aug, Nov). Between quarters the loader
refreshes bank status (failures, mergers) once a week.
"""
from __future__ import annotations

import io
import json
import zipfile
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

API = "https://api.fdic.gov/banks"
NOTES = Path(__file__).resolve().parents[2] / "registry" / "bank_notes.yaml"
FIELDS = ["CERT", "REPDTE", "NAME", "CITY", "STALP", "ASSET", "LNLSGR", "LNREMULT", "P3REMULT", "P9REMULT", "NAREMULT",
          "NTREMULT", "EQ", "RBCT1J", "RBC1AAJ", "RBCRWAJ", "LNRECONS", "LNRENROT", "LNATRES", "NCLNLS", "ROA"]
TREND_FIELDS = ["CERT", "NAME", "LNREMULT", "P3REMULT", "P9REMULT", "NAREMULT"]
INST_FIELDS = ["CERT", "NAME", "CITY", "STALP", "NAMEHCR", "WEBADDR", "REGAGNT", "CBSA", "ACTIVE"]
REFRESH_DAYS = 7     # re-pull status between quarters this often


def quarter_ends(latest: str, n: int) -> list[str]:
    """latest 'YYYYMMDD' quarter-end, then the n-1 before it."""
    y, m = int(latest[:4]), int(latest[4:6])
    out = []
    for _ in range(n):
        d = {3: 31, 6: 30, 9: 30, 12: 31}[m]
        out.append(f"{y}{m:02d}{d}")
        m -= 3
        if m <= 0:
            m += 12
            y -= 1
    return out


def qlabel(repdte: str) -> str:
    return f"Q{(int(repdte[4:6]) - 1) // 3 + 1}-{repdte[2:4]}"


def score(fin: dict[str, pd.DataFrame], inst: pd.DataFrame, failures: pd.DataFrame, notes: dict) -> pd.DataFrame:
    """One row per bank that filed in the latest quarter. fin maps REPDTE -> call report rows ($ thousands)."""
    qs = sorted(fin, reverse=True)
    cur = fin[qs[0]].set_index("CERT")
    def nz(s):
        return s.replace(0, np.nan)
    def nc_rate(df):
        df = df.set_index("CERT")
        return (df.P9REMULT + df.NAREMULT) / nz(df.LNREMULT)
    q_prev = qs[1] if len(qs) > 1 else None
    q_yr = quarter_ends(qs[0], 5)[4]
    q_2y = quarter_ends(qs[0], 9)[8]
    month = int(qs[0][4:6])

    o = pd.DataFrame(index=cur.index)
    o["name"] = cur.NAME.str.title()
    o["city"] = cur.CITY.str.title()
    o["state"] = cur.STALP
    ii = inst.set_index("CERT") if len(inst) else pd.DataFrame(columns=INST_FIELDS[1:])
    o["holding_co"] = ii.NAMEHCR.reindex(o.index).fillna("").str.title()
    o["regulator"] = ii.REGAGNT.reindex(o.index)
    o["website"] = ii.WEBADDR.reindex(o.index)
    o["metro"] = ii.CBSA.reindex(o.index).fillna("")
    o["assets"] = cur.ASSET * 1e3
    o["loans"] = cur.LNLSGR * 1e3
    o["mf"] = cur.LNREMULT * 1e3
    cap = cur.RBCT1J + cur.LNATRES            # proxy for total risk-based capital
    o["mf_pct_loans"] = cur.LNREMULT / nz(cur.LNLSGR)
    o["mf_pct_cap"] = cur.LNREMULT / nz(cap)
    o["cre_pct_cap"] = (cur.LNRECONS + cur.LNREMULT + cur.LNRENROT) / nz(cap)
    o["lev"] = cur.RBC1AAJ / 100
    o["rbc"] = cur.RBCRWAJ / 100
    o["pd30"] = cur.P3REMULT * 1e3
    o["pd90"] = cur.P9REMULT * 1e3
    o["nonaccrual"] = cur.NAREMULT * 1e3
    o["nc"] = (cur.P9REMULT + cur.NAREMULT) * 1e3
    o["pd_rate"] = cur.P3REMULT / nz(cur.LNREMULT)
    o["nc_rate"] = nc_rate(fin[qs[0]])
    o["nc_rate_prev"] = nc_rate(fin[q_prev]).reindex(o.index) if q_prev in fin else np.nan
    o["nc_rate_yr"] = nc_rate(fin[q_yr]).reindex(o.index) if q_yr in fin else np.nan
    o["nc_rate_2y"] = nc_rate(fin[q_2y]).reindex(o.index) if q_2y in fin else np.nan
    o["nc_chg_q"] = o.nc_rate - o.nc_rate_prev
    o["nc_chg_yoy"] = o.nc_rate - o.nc_rate_yr
    o["nco_ytd"] = cur.NTREMULT * 1e3
    o["nco_rate"] = (cur.NTREMULT * 12 / month) / nz(cur.LNREMULT)   # year-to-date, annualized
    o["mf_chg_yoy"] = (cur.LNREMULT / nz(fin[q_yr].set_index("CERT").LNREMULT.reindex(o.index)) - 1) if q_yr in fin else np.nan
    o["nc_pct_loans_all"] = cur.NCLNLS / nz(cur.LNLSGR)
    o["roa"] = cur.ROA / 100

    o["nyc"] = o.metro.str.startswith("New York-Newark") & (o.mf_pct_loans >= 0.15) & (cur.LNREMULT >= 50_000)

    elig = (cur.LNREMULT >= 10_000) & ((o.mf_pct_loans >= 0.03) | (cur.LNREMULT >= 500_000))
    ncr = o.nc_rate.fillna(0).clip(upper=1)
    pdr = o.pd_rate.fillna(0).clip(upper=1)
    nco = o.nco_rate.fillna(0).clip(lower=0)
    o["problem"] = ncr + 0.5 * pdr + 2 * nco
    o["pts_sev"] = (o.problem / 0.10).clip(upper=1) * 50
    o["pts_conc"] = (o.mf_pct_cap.fillna(0) / 3.0).clip(upper=1) * 25
    o["pts_trend"] = (o.nc_chg_yoy.fillna(0).clip(lower=0) / 0.05).clip(upper=1) * 15
    o["pts_cap"] = ((0.10 - o.lev.fillna(0.10)) / 0.04).clip(lower=0, upper=1) * 10
    o["score"] = (o.pts_sev + o.pts_conc + o.pts_trend + o.pts_cap).round(1).where(elig)

    def tier(r):
        if not elig[r.name]:
            return 0
        n, p, c = r.nc_rate if r.nc_rate == r.nc_rate else 0, r.pd_rate if r.pd_rate == r.pd_rate else 0, r.mf_pct_cap or 0
        if n >= 0.03 and (c >= 1.0 or r.nc >= 25e6):
            return 1
        if n >= 0.03:
            return 2
        if (n >= 0.01 or p >= 0.02) and c >= 1.0:
            return 3
        if c >= 2.0:
            return 4
        return 5
    o["tier"] = o.apply(tier, axis=1)

    active = set(ii.index[ii.ACTIVE.astype(str) == "1"]) if "ACTIVE" in ii else set(ii.index)
    o["status"] = np.where(o.index.isin(active), "Active", "Merged or closed")
    if len(failures):
        f = failures.set_index("CERT")
        for c in o.index.intersection(f.index):
            r = f.loc[c] if not isinstance(f.loc[c], pd.DataFrame) else f.loc[c].iloc[0]
            o.loc[c, "status"] = f"Failed {r.FAILDATE}" + (f"; bought by {str(r.BIDNAME).title()}" if r.BIDNAME else "")
    o["note"] = [notes.get(int(c), {}).get("note") for c in o.index]
    o["note_as_of"] = [notes.get(int(c), {}).get("as_of") for c in o.index]
    o["repdte"] = pd.Timestamp(qs[0]).date()
    return o.reset_index().rename(columns={"CERT": "cert"})


def trend(fin: dict[str, pd.DataFrame], exclude: list[int]) -> pd.DataFrame:
    rows = []
    for q in sorted(fin):
        df = fin[q]
        nc = df.P9REMULT + df.NAREMULT
        ex = ~df.CERT.isin(exclude)
        rows.append({"repdte": pd.Timestamp(q).date(), "banks": len(df), "mf": df.LNREMULT.sum() * 1e3, "nc": nc.sum() * 1e3,
                     "pd30": df.P3REMULT.sum() * 1e3, "mf_ex": df.LNREMULT[ex].sum() * 1e3, "nc_ex": nc[ex].sum() * 1e3})
    return pd.DataFrame(rows)


def load_notes() -> dict:
    if not NOTES.exists():
        return {}
    d = yaml.safe_load(NOTES.read_text()) or {}
    return {int(k): v for k, v in (d.get("notes") or {}).items()}


class FdicBanksLoader(Loader):
    source_id = "fdic_banks"
    standalone = True
    min_banks = 3000     # a smaller latest quarter means a partial download

    def api(self, path: str, **params) -> list[dict]:
        r = self.get(f"{API}/{path}", format="json", **params)
        return [x["data"] for x in r.json()["data"]]

    def fetch(self) -> list[RawFile]:
        latest = self.api("financials", fields="REPDTE", sort_by="REPDTE", sort_order="DESC", limit=1)[0]["REPDTE"]
        if self.ctx:
            with self.ctx.conn.cursor() as cur:
                cur.execute("select to_regclass('core.bank') is not null")
                if cur.fetchone()[0]:
                    cur.execute("select max(repdte), max(updated_at) > now() - make_interval(days => %s) from core.bank", (REFRESH_DAYS,))
                    have, fresh = cur.fetchone()
                    if have and have.strftime("%Y%m%d") == latest and fresh:
                        return []
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for i, q in enumerate(quarter_ends(latest, 9)):
                full = i in (0, 1, 4, 8)
                rows = self.api("financials", filters=f"REPDTE:{q}", fields=",".join(FIELDS if full else TREND_FIELDS), limit=10000)
                if rows:
                    z.writestr(f"fin_{q}.json", json.dumps(rows))
            z.writestr("inst.json", json.dumps(self.api("institutions", filters="ACTIVE:1", fields=",".join(INST_FIELDS), limit=10000)))
            fails = self.api("failures", fields="CERT,NAME,FAILDATE,BIDNAME", sort_by="FAILDATE", sort_order="DESC", limit=200)
            z.writestr("failures.json", json.dumps(fails))
            z.writestr("notes.json", json.dumps(load_notes()))
        return [RawFile(dataset="call_reports", data=buf.getvalue(), ext="zip", url=f"{API}/financials")]

    def parse(self, raw: RawFile) -> Parsed:
        z = zipfile.ZipFile(io.BytesIO(raw.data))
        fin = {}
        for n in z.namelist():
            if n.startswith("fin_"):
                df = pd.DataFrame(json.loads(z.read(n)))
                for c in df.columns:
                    if c not in ("NAME", "CITY", "STALP", "REPDTE"):
                        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0) if c != "CERT" else df[c].astype(int)
                fin[n[4:12]] = df
        inst = pd.DataFrame(json.loads(z.read("inst.json")))
        if len(inst):
            inst["CERT"] = inst.CERT.astype(int)
        fails = pd.DataFrame(json.loads(z.read("failures.json")))
        if len(fails):
            fails["CERT"] = pd.to_numeric(fails.CERT, errors="coerce")
            fails = fails.dropna(subset=["CERT"]).astype({"CERT": int})
        notes = {int(k): v for k, v in json.loads(z.read("notes.json")).items()}
        banks = score(fin, inst, fails, notes)
        top2 = banks.nlargest(2, "nc")
        tr = trend(fin, top2.cert.tolist())
        meta = {"repdte": str(banks.repdte.iloc[0]), "quarter": qlabel(max(fin)), "ex_names": top2.name.tolist()}

        if len(banks) < self.min_banks:
            raise ValueError(f"only {len(banks)} banks in the latest quarter; expected 4,000+")
        p = Parsed(obs=pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"]), geos=empty_geos(),
                   expectations=Expectations(min_rows=0))
        last = tr.iloc[-1]
        p.notes = {"quarter": meta["quarter"], "banks": len(banks), "flagged": int(banks.tier.between(1, 3).sum()),
                   "mf_noncurrent_bn": round(last.nc / 1e9, 2), "excluded": ", ".join(meta["ex_names"])}

        cols = [c for c in banks.columns]
        def write(conn) -> int:
            with conn.cursor() as cur:
                cur.execute("delete from core.bank")
                with cur.copy(f"copy core.bank ({', '.join(cols)}) from stdin") as cp:
                    for r in banks[cols].itertuples(index=False):
                        cp.write_row([None if (v is None or (isinstance(v, float) and np.isnan(v))) else
                                      (bool(v) if isinstance(v, np.bool_) else (int(v) if isinstance(v, np.integer) else v)) for v in r])
                cur.execute("delete from core.bank_mf_trend")
                with cur.copy("copy core.bank_mf_trend (repdte, banks, mf, nc, pd30, mf_ex, nc_ex) from stdin") as cp:
                    for r in tr.itertuples(index=False):
                        cp.write_row([r.repdte, int(r.banks), float(r.mf), float(r.nc), float(r.pd30), float(r.mf_ex), float(r.nc_ex)])
                cur.execute("insert into core.bank_meta (id, meta, updated_at) values (1, %s, now()) "
                            "on conflict (id) do update set meta = excluded.meta, updated_at = now()", (json.dumps(meta),))
            return len(banks)
        p.write = write
        return p
