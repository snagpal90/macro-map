"""FDIC call report multifamily scoring."""
import pandas as pd

from pipeline.loaders.fdic_banks import qlabel, quarter_ends, score, trend


def fin_rows(q, rows):
    cols = ["CERT", "NAME", "CITY", "STALP", "ASSET", "LNLSGR", "LNREMULT", "P3REMULT", "P9REMULT", "NAREMULT", "NTREMULT",
            "EQ", "RBCT1J", "RBC1AAJ", "RBCRWAJ", "LNRECONS", "LNRENROT", "LNATRES", "NCLNLS", "ROA"]
    df = pd.DataFrame(rows, columns=cols)
    df["REPDTE"] = q
    return df


def test_quarters():
    assert quarter_ends("20260930", 5) == ["20260930", "20260630", "20260331", "20251231", "20250930"]
    assert qlabel("20260930") == "Q3-26" and qlabel("20251231") == "Q4-25"


def test_score_and_tiers():
    # a: concentrated, 8% noncurrent -> tier 1; b: clean, MF 2.5x capital -> tier 4; c: tiny MF book -> not scored
    cur = [[1, "BANK A", "NEW YORK", "NY", 1e6, 8e5, 4e5, 4e3, 0, 32e3, 3e3, 1e5, 9e4, 9.0, 13.0, 0, 1e5, 1e4, 4e4, 0.5],
           [2, "BANK B", "AUSTIN", "TX", 1e6, 8e5, 2.5e5, 0, 0, 0, 0, 1e5, 9e4, 11.0, 14.0, 0, 5e4, 1e4, 0, 1.0],
           [3, "BANK C", "AMES", "IA", 2e5, 1e5, 500, 0, 0, 0, 0, 2e4, 2e4, 10.0, 15.0, 0, 0, 1e3, 0, 1.0]]
    yr = [[1, "BANK A", "NEW YORK", "NY", 1e6, 8e5, 3.5e5, 0, 0, 3.5e3, 0, 1e5, 9e4, 9.0, 13.0, 0, 1e5, 1e4, 0, 0.5],
          [2, "BANK B", "AUSTIN", "TX", 1e6, 8e5, 2.5e5, 0, 0, 0, 0, 1e5, 9e4, 11.0, 14.0, 0, 5e4, 1e4, 0, 1.0]]
    fin = {"20260930": fin_rows("20260930", cur), "20250930": fin_rows("20250930", yr)}
    inst = pd.DataFrame([{"CERT": 1, "NAMEHCR": "A CORP", "WEBADDR": "", "REGAGNT": "FDIC", "CBSA": "New York-Newark-Jersey City, NY-NJ", "ACTIVE": 1},
                         {"CERT": 2, "NAMEHCR": "", "WEBADDR": "", "REGAGNT": "OCC", "CBSA": "Austin-Round Rock, TX", "ACTIVE": 0}])
    fails = pd.DataFrame([{"CERT": 2, "NAME": "BANK B", "FAILDATE": "11/27/2026", "BIDNAME": "BIG BANK"}])
    b = score(fin, inst, fails, {1: {"note": "hi", "as_of": "Q3-26"}}).set_index("cert")
    a = b.loc[1]
    assert a.nc == 32e6 and abs(a.nc_rate - 0.08) < 1e-9 and a.tier == 1 and a.nyc
    assert abs(a.nc_chg_yoy - 0.07) < 1e-9 and a.note == "hi" and a.status == "Active"
    assert abs(a.nco_rate - 3e3 * 4 / 3 / 4e5) < 1e-12
    assert b.loc[2].tier == 4 and b.loc[2].status.startswith("Failed 11/27/2026; bought by Big Bank")
    assert b.loc[3].tier == 0 and pd.isna(b.loc[3].score) and b.loc[3].status == "Merged or closed"
    assert 0 <= a.score <= 100 and a.score > b.loc[2].score
    t = trend(fin, [1])
    assert list(t.nc) == [3.5e6, 32e6] and list(t.nc_ex) == [0, 0]


def test_write_and_read(conn):
    import io, json, zipfile
    from pipeline.loaders.base import RawFile
    from pipeline.loaders.fdic_banks import FdicBanksLoader, FIELDS
    row = dict(zip(FIELDS, [1, "20260930", "BANK A", "NEW YORK", "NY", 1e6, 8e5, 4e5, 4e3, 0, 32e3, 3e3, 1e5, 9e4, 9.0, 13.0, 0, 1e5, 1e4, 4e4, 0.5]))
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
    assert out["meta"]["quarter"] == "Q3-26" and len(out["trend"]) == 1
    b = out["banks"][0]
    assert b["tier"] == 1 and b["nyc"] is True and b["note"] == "hi" and b["nc"] == 32e6
