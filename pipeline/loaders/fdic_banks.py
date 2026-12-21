"""FDIC call report data: every insured bank's commercial real estate loan books (multifamily, investor CRE,
construction), their delinquency, charge-offs and capital, scored for distress by loan type.
Feeds the Banks tab (core.bank, core.bank_trend), not map layers.

These are loans the bank still holds (call report schedule RC-C): loans it sold or securitized are gone.
New call report quarters post about 8 weeks after quarter-end (Feb, May, Aug, Nov). Between quarters the loader
refreshes bank status (failures, mergers) once a week.
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

API = "https://api.fdic.gov/banks"
NOTES = Path(__file__).resolve().parents[2] / "registry" / "bank_notes.yaml"

# Loan types. Call report field stems: balance LN<x>, 30-89 days P3<x>, 90+ days P9<x>, nonaccrual NA<x>,
# year-to-date net charge-offs NT<x>. "all" is the regulators' CRE concentration base (construction + multifamily
# + non-owner-occupied nonfarm nonresidential). conc_full: loans/capital multiple that earns full concentration
# points; conc_hi / conc_vhi: thresholds for "concentrated" (tiers 1, 3) and "very concentrated" (tier 4).
SEGMENTS = {
    "mf":   {"stems": ["REMULT"], "conc_full": 3.0, "conc_hi": 1.0, "conc_vhi": 2.0},
    "cre":  {"stems": ["RENROT"], "conc_full": 3.0, "conc_hi": 1.0, "conc_vhi": 2.0},
    "cons": {"stems": ["RECONS"], "conc_full": 1.0, "conc_hi": 0.5, "conc_vhi": 1.0},
    "all":  {"stems": ["REMULT", "RENROT", "RECONS"], "conc_full": 4.0, "conc_hi": 3.0, "conc_vhi": 4.0},
}
STEMS = ["REMULT", "RENROT", "RECONS"]
LOAN_FIELDS = [f"{p}{s}" for s in STEMS for p in ("LN", "P3", "P9", "NA", "NT")]
FIELDS = ["CERT", "REPDTE", "NAME", "CITY", "STALP", "ASSET", "LNLSGR", "EQ", "RBCT1J", "RBC1AAJ", "RBCRWAJ",
          "LNATRES", "NCLNLS", "ROA", *LOAN_FIELDS]
TREND_FIELDS = ["CERT", "NAME", *[f"{p}{s}" for s in STEMS for p in ("LN", "P3", "P9", "NA")]]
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


def nz(s):
    return s.replace(0, np.nan)


def seg_sums(df: pd.DataFrame, seg: str) -> pd.DataFrame:
    """Balance, 30-89, 90+, nonaccrual and YTD charge-offs for one loan type, indexed by CERT ($ thousands)."""
    st = SEGMENTS[seg]["stems"]
    d = df.set_index("CERT")
    def get(p):
        return sum(d[f"{p}{s}"] if f"{p}{s}" in d else 0 for s in st)
    return pd.DataFrame({"bal": get("LN"), "p3": get("P3"), "p9": get("P9"), "na": get("NA"), "nt": get("NT")}, index=d.index)


def score_segment(fin: dict[str, pd.DataFrame], seg: str, cap: pd.Series, loans: pd.Series, lev: pd.Series) -> pd.DataFrame:
    qs = sorted(fin, reverse=True)
    cfg = SEGMENTS[seg]
    cur = seg_sums(fin[qs[0]], seg)
    def rate(q):
        if q not in fin:
            return pd.Series(np.nan, index=cur.index)
        s = seg_sums(fin[q], seg)
        return ((s.p9 + s.na) / nz(s.bal)).reindex(cur.index)
    q_prev, q_yr = quarter_ends(qs[0], 2)[1], quarter_ends(qs[0], 5)[4]
    month = int(qs[0][4:6])
    o = pd.DataFrame(index=cur.index)
    o["bal"] = cur.bal * 1e3
    o["pct_loans"] = cur.bal / nz(loans)
    o["pct_cap"] = cur.bal / nz(cap)
    o["pd30"] = cur.p3 * 1e3
    o["nc"] = (cur.p9 + cur.na) * 1e3
    o["pd_rate"] = cur.p3 / nz(cur.bal)
    o["nc_rate"] = (cur.p9 + cur.na) / nz(cur.bal)
    o["nc_rate_yr"] = rate(q_yr)
    o["nc_chg_q"] = o.nc_rate - rate(q_prev)
    o["nc_chg_yoy"] = o.nc_rate - o.nc_rate_yr
    o["nco_rate"] = (cur.nt * 12 / month) / nz(cur.bal)          # year-to-date, annualized
    o["bal_chg_yoy"] = (cur.bal / nz(seg_sums(fin[q_yr], seg).bal.reindex(cur.index)) - 1) if q_yr in fin else np.nan

    elig = (cur.bal >= 10_000) & ((o.pct_loans >= 0.03) | (cur.bal >= 500_000))
    ncr = o.nc_rate.fillna(0).clip(upper=1)
    pdr = o.pd_rate.fillna(0).clip(upper=1)
    nco = o.nco_rate.fillna(0).clip(lower=0)
    problem = ncr + 0.5 * pdr + 2 * nco
    pts = ((problem / 0.10).clip(upper=1) * 50
           + (o.pct_cap.fillna(0) / cfg["conc_full"]).clip(upper=1) * 25
           + (o.nc_chg_yoy.fillna(0).clip(lower=0) / 0.05).clip(upper=1) * 15
           + ((0.10 - lev.fillna(0.10)) / 0.04).clip(lower=0, upper=1) * 10)
    o["score"] = pts.round(1).where(elig)

    c = o.pct_cap.fillna(0)
    t = np.select([ncr.ge(0.03) & (c.ge(cfg["conc_hi"]) | o.nc.ge(25e6)), ncr.ge(0.03),
                   (ncr.ge(0.01) | pdr.ge(0.02)) & c.ge(cfg["conc_hi"]), c.ge(cfg["conc_vhi"])], [1, 2, 3, 4], 5)
    o["tier"] = np.where(elig, t, 0)
    return o


def score(fin: dict[str, pd.DataFrame], inst: pd.DataFrame, failures: pd.DataFrame, notes: dict) -> pd.DataFrame:
    """One row per bank that filed in the latest quarter, with a 'seg' dict of metrics per loan type.
    fin maps REPDTE -> call report rows ($ thousands)."""
    qs = sorted(fin, reverse=True)
    cur = fin[qs[0]].set_index("CERT")
    cap = cur.RBCT1J + cur.LNATRES            # proxy for total risk-based capital
    lev = cur.RBC1AAJ / 100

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
    o["lev"] = lev
    o["rbc"] = cur.RBCRWAJ / 100
    o["nc_pct_loans_all"] = cur.NCLNLS / nz(cur.LNLSGR)
    o["roa"] = cur.ROA / 100

    segs = {k: score_segment(fin, k, cap, cur.LNLSGR, lev) for k in SEGMENTS}
    o["nyc"] = o.metro.str.startswith("New York-Newark") & (segs["mf"].pct_loans >= 0.15) & (segs["mf"].bal >= 50e6)
    o["seg"] = [{k: {c: (None if pd.isna(v) else (int(v) if c == "tier" else float(v))) for c, v in segs[k].loc[i].items()}
                 for k in SEGMENTS} for i in o.index]

    active = set(ii.index[ii.ACTIVE.astype(str) == "1"]) if "ACTIVE" in ii else set(ii.index)
    o["status"] = np.where(o.index.isin(active), "Active", "Merged or closed")
    if len(failures):
        f = failures.drop_duplicates("CERT").set_index("CERT")
        for c in o.index.intersection(f.index):
            r = f.loc[c]
            o.loc[c, "status"] = f"Failed {r.FAILDATE}" + (f"; bought by {str(r.BIDNAME).title()}" if r.BIDNAME else "")
    o["note"] = [notes.get(int(c), {}).get("note") for c in o.index]
    o["note_as_of"] = [notes.get(int(c), {}).get("as_of") for c in o.index]
    o["repdte"] = pd.Timestamp(qs[0]).date()
    return o.reset_index().rename(columns={"CERT": "cert"})


def trend(fin: dict[str, pd.DataFrame], exclude: dict[str, list[int]]) -> pd.DataFrame:
    """Industry totals per quarter and loan type, also without each type's largest problem books."""
    rows = []
    for q in sorted(fin):
        for seg in SEGMENTS:
            s = seg_sums(fin[q], seg)
            nc = s.p9 + s.na
            ex = ~s.index.isin(exclude.get(seg, []))
            rows.append({"repdte": pd.Timestamp(q).date(), "segment": seg, "banks": len(s), "bal": s.bal.sum() * 1e3,
                         "nc": nc.sum() * 1e3, "pd30": s.p3.sum() * 1e3, "bal_ex": s.bal[ex].sum() * 1e3, "nc_ex": nc[ex].sum() * 1e3})
    return pd.DataFrame(rows)


def load_notes() -> dict:
    if not NOTES.exists():
        return {}
    d = yaml.safe_load(NOTES.read_text()) or {}
    return {int(k): v for k, v in (d.get("notes") or {}).items()}


def clean(v):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    if isinstance(v, np.bool_):
        return bool(v)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, dict):
        return json.dumps(v)
    return v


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
                full = i in (0, 1, 4)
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
        if len(banks) < self.min_banks:
            raise ValueError(f"only {len(banks)} banks in the latest quarter; expected 4,000+")
        top2 = {seg: banks.assign(_nc=banks.seg.map(lambda s, k=seg: s[k]["nc"] or 0)).nlargest(2, "_nc") for seg in SEGMENTS}
        tr = trend(fin, {seg: t.cert.tolist() for seg, t in top2.items()})
        meta = {"repdte": str(banks.repdte.iloc[0]), "quarter": qlabel(max(fin)),
                "ex_names": {seg: t.name.tolist() for seg, t in top2.items()}}

        p = Parsed(obs=pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"]), geos=empty_geos(),
                   expectations=Expectations(min_rows=0))
        last = tr[tr.repdte == tr.repdte.max()].set_index("segment")
        p.notes = {"quarter": meta["quarter"], "banks": len(banks),
                   **{f"flagged_{s}": int(banks.seg.map(lambda x, k=s: 1 <= x[k]["tier"] <= 3).sum()) for s in SEGMENTS},
                   **{f"noncurrent_bn_{s}": round(last.loc[s, "nc"] / 1e9, 2) for s in SEGMENTS}}

        cols = [c for c in banks.columns if c != "seg"] + ["seg"]

        def write(conn) -> int:
            with conn.cursor() as cur:
                cur.execute("delete from core.bank")
                with cur.copy(f"copy core.bank ({', '.join(cols)}) from stdin") as cp:
                    for r in banks[cols].itertuples(index=False):
                        cp.write_row([clean(v) for v in r])
                cur.execute("delete from core.bank_trend")
                with cur.copy("copy core.bank_trend (repdte, segment, banks, bal, nc, pd30, bal_ex, nc_ex) from stdin") as cp:
                    for r in tr.itertuples(index=False):
                        cp.write_row([r.repdte, r.segment, int(r.banks), float(r.bal), float(r.nc), float(r.pd30), float(r.bal_ex), float(r.nc_ex)])
                cur.execute("insert into core.bank_meta (id, meta, updated_at) values (1, %s, now()) "
                            "on conflict (id) do update set meta = excluded.meta, updated_at = now()", (json.dumps(meta),))
            return len(banks)
        p.write = write
        return p
