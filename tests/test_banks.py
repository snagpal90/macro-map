"""FDIC call report CRE scoring by loan type."""
import io
import json
import zipfile

import pandas as pd

from pipeline.loaders.fdic_banks import FIELDS, WARN, qlabel, quarter_ends, score, trend

BASE = {"ASSET": 1e6, "LNLSGR": 8e5, "EQ": 1e5, "RBCT1J": 9e4, "RBC1AAJ": 9.0, "RBCRWAJ": 13.0, "LNATRES": 1e4, "NCLNLS": 4e4, "ROA": 0.5,
        "LIAB": 9e5, "BRO": 0, "OTHBFHLB": 0, "SCAA": 0, "SCAF": 0, "SCHA": 0, "SCHF": 0}


def bank(cert, name, city, st, q, mf=(0, 0, 0, 0, 0), cre=(0, 0, 0, 0, 0), cons=(0, 0, 0, 0, 0), **kw):
    """mf/cre/cons: (balance, 30-89, 90+, nonaccrual, YTD charge-offs) in $ thousands."""
    r = {"CERT": cert, "REPDTE": q, "NAME": name, "CITY": city, "STALP": st, **BASE, **kw}
    for stem, v in (("REMULT", mf), ("RENROT", cre), ("RECONS", cons)):
        for p, x in zip(("LN", "P3", "P9", "NA", "NT"), v):
            r[f"{p}{stem}"] = x
    return r


def fins(rows_by_q):
    return {q: pd.DataFrame(rows) for q, rows in rows_by_q.items()}


def test_quarters():
    assert quarter_ends("20260930", 5) == ["20260930", "20260630", "20260331", "20251231", "20250930"]
    assert qlabel("20260930") == "Q3-26" and qlabel("20251231") == "Q4-25"


def test_score_and_tiers():
    q, y = "20260930", "20250930"
    fin = fins({
        q: [bank(1, "BANK A", "NEW YORK", "NY", q, mf=(4e5, 4e3, 0, 32e3, 3e3), cre=(1e5, 0, 0, 0, 0), cons=(5e4, 0, 0, 5e3, 0)),
            bank(2, "BANK B", "AUSTIN", "TX", q, mf=(2.5e5, 0, 0, 0, 0), cre=(5e4, 0, 0, 0, 0), RBC1AAJ=11.0),
            bank(3, "BANK C", "AMES", "IA", q, mf=(500, 0, 0, 0, 0), ASSET=2e5, LNLSGR=1e5, RBCT1J=2e4, RBC1AAJ=10.0)],
        y: [bank(1, "BANK A", "NEW YORK", "NY", y, mf=(3.5e5, 0, 0, 3.5e3, 0), cre=(1e5, 0, 0, 0, 0)),
            bank(2, "BANK B", "AUSTIN", "TX", y, mf=(2.5e5, 0, 0, 0, 0), cre=(5e4, 0, 0, 0, 0), RBC1AAJ=11.0)],
    })
    inst = pd.DataFrame([{"CERT": 1, "NAMEHCR": "A CORP", "WEBADDR": "", "REGAGNT": "FDIC", "CBSA": "New York-Newark-Jersey City, NY-NJ", "ACTIVE": 1},
                         {"CERT": 2, "NAMEHCR": "", "WEBADDR": "", "REGAGNT": "OCC", "CBSA": "Austin-Round Rock, TX", "ACTIVE": 0}])
    fails = pd.DataFrame([{"CERT": 2, "NAME": "BANK B", "FAILDATE": "11/27/2026", "BIDNAME": "BIG BANK"}])
    b = score(fin, inst, fails, {1: {"note": "hi", "as_of": "Q3-26"}}).set_index("cert")
    a = b.loc[1]
    mf = a.seg["mf"]
    assert mf["nc"] == 32e6 and abs(mf["nc_rate"] - 0.08) < 1e-9 and mf["tier"] == 1 and a.nyc
    assert abs(mf["nc_chg_yoy"] - 0.07) < 1e-9 and a.note == "hi" and a.status == "Active"
    assert abs(mf["nco_rate"] - 3e3 * 4 / 3 / 4e5) < 1e-12
    assert a.seg["cons"]["nc_rate"] == 0.1 and a.seg["cons"]["tier"] == 1          # 0.5x capital meets the construction threshold
    allx = a.seg["all"]
    assert allx["bal"] == 5.5e8 and allx["nc"] == 37e6
    assert a.seg["cre"]["tier"] == 5 and a.seg["cre"]["nc_rate"] == 0
    assert b.loc[2].seg["mf"]["tier"] == 4 and b.loc[2].status.startswith("Failed 11/27/2026; bought by Big Bank")
    assert b.loc[3].seg["mf"]["tier"] == 0 and b.loc[3].seg["mf"]["score"] is None and b.loc[3].status == "Merged or closed"
    assert 0 <= mf["score"] <= 100 and mf["score"] > b.loc[2].seg["mf"]["score"]
    t = trend(fin, {"mf": [1]}).set_index(["segment", "repdte"])
    assert list(t.loc["mf"].nc) == [3.5e6, 32e6] and list(t.loc["mf"].nc_ex) == [0, 0]
    assert list(t.loc["all"].nc) == [3.5e6, 37e6]


def test_write_and_read(conn):
    from pipeline.loaders.base import RawFile
    from pipeline.loaders.fdic_banks import FdicBanksLoader
    row = bank(1, "BANK A", "NEW YORK", "NY", "20260930", mf=(4e5, 4e3, 0, 32e3, 3e3))
    assert set(FIELDS) <= set(row)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("fin_20260930.json", json.dumps([row]))
        z.writestr("inst.json", json.dumps([{"CERT": 1, "NAME": "Bank A", "CITY": "New York", "STALP": "NY", "NAMEHCR": "",
                                             "WEBADDR": "", "REGAGNT": "FDIC", "CBSA": "New York-Newark-Jersey City, NY-NJ", "ACTIVE": 1}]))
        z.writestr("failures.json", "[]")
        z.writestr("notes.json", json.dumps({"1": {"note": "hi", "as_of": "Q3-26"}}))
    ld = FdicBanksLoader([])
    ld.min_banks = 1
    p = ld.parse(RawFile(dataset="call_reports", data=buf.getvalue(), ext="zip"))
    assert p.write(conn) == 1
    conn.commit()
    with conn.cursor() as cur:
        cur.execute("select public.mm_banks()")
        out = cur.fetchone()[0]
    assert out["meta"]["quarter"] == "Q3-26" and len(out["trend"]) == 4
    b = out["banks"][0]
    assert b["nyc"] is True and b["note"] == "hi"
    mf = b["seg"]["mf"]                  # [bal, pct_loans, pct_cap, pd30, nc, ..., score, tier]
    assert mf[0] == 4e8 and mf[4] == 32e6 and mf[13] == 1 and b["seg"]["cre"] is None
    assert b["warn"] == [] and "unreal_pct_t1" in b


def test_forward_warnings():
    q, p, old = "20260930", "20260630", "20230930"
    big = dict(cre=(2.4e5, 5e3, 0, 0, 0), cons=(1.2e5, 0, 0, 0, 0))             # all CRE 3.6x capital (1e5), construction 1.2x
    fin = fins({
        q: [bank(1, "BANK A", "X", "NY", q, mf=(0, 0, 0, 0, 0), **big, SCAA=5e4, SCAF=3e4, SCHA=2e4, SCHF=1.5e4, BRO=2e5, OTHBFHLB=5e4),
            bank(2, "BANK B", "Y", "TX", q, cre=(1e5, 0, 0, 0, 0))],
        p: [bank(1, "BANK A", "X", "NY", p, **dict(big, cre=(2.4e5, 0, 0, 0, 0))), bank(2, "BANK B", "Y", "TX", p, cre=(1e5, 0, 0, 0, 0))],
        old: [bank(1, "BANK A", "X", "NY", old, cre=(1.5e5, 0, 0, 0, 0), cons=(5e4, 0, 0, 0, 0)), bank(2, "BANK B", "Y", "TX", old, cre=(1e5, 0, 0, 0, 0))],
    })
    b = score(fin, pd.DataFrame(), pd.DataFrame(), {}).set_index("cert")
    a = b.loc[1]
    assert abs(a.cre_growth_3y - 0.8) < 1e-9                                      # 3.6e5 vs 2.0e5
    assert a.unreal_loss == 25e6 and abs(a.unreal_pct_t1 - 25e3 / 9e4) < 1e-9
    assert abs(a.wholesale_pct - 2.5e5 / 9e5) < 1e-9
    assert set(a.warn) == {"cre_conc", "cons_conc", "wholesale", "pd_rising"}     # unrealized 28% of T1: under 35%
    assert b.loc[2].warn == [] and abs(b.loc[2].cre_growth_3y) < 1e-9
    assert set(WARN) >= set(a.warn)
