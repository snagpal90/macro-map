"""Market cycle view: rent momentum, supply and yield per metro."""
import pandas as pd

from pipeline import market_cycle as mc


def frame(rows):
    return pd.DataFrame(rows, columns=["geo_id", "period", "value"]).assign(period=lambda d: pd.to_datetime(d.period))


def test_compute():
    months = pd.date_range("2024-01-01", "2026-11-01", freq="MS")
    rent = [("cbsa:1", m, 1000 * 1.01 ** i) for i, m in enumerate(months)]          # +1% a month
    rent += [("cbsa:2", m, 1500 - 5 * i) for i, m in enumerate(months)]             # falling
    s = {
        "pop_total": frame([("cbsa:1", "2025-07-01", 2e6), ("cbsa:2", "2025-07-01", 5e5), ("cbsa:3", "2025-07-01", 5e4)]),
        "zori_mf": frame(rent),
        "zori": frame([(g, m, 1200.0) for g in ("cbsa:1", "cbsa:2") for m in months]),
        "zhvi": frame([(g, m, 240000.0) for g in ("cbsa:1", "cbsa:2") for m in months]),
        "permits_units_5plus": frame([("cbsa:1", f"{y}-01-01", v) for y, v in ((2021, 900), (2022, 1000), (2023, 800), (2024, 300), (2025, 500))]),
        "acs_housing_units": frame([("cbsa:1", "2024-01-01", 80000.0)]),
    }
    df, asof = mc.compute(s)
    assert list(df.index) == ["cbsa:1", "cbsa:2"]                         # 50k metro under the floor
    r = df.loc["cbsa:1"]
    assert abs(r.mf_rent_12m - 100 * (1.01 ** 12 - 1)) < 1e-6 and abs(r.mf_rent_6m - r.mf_rent_12m) < 1e-6
    assert abs(r.pipeline_pct - 1.0) < 1e-9                               # (300 + 500) / 80,000
    assert abs(r.permits_vs_peak + 50) < 1e-9 and abs(r.gross_yield - 6.0) < 1e-9 and r.rent_vs_peak == 0
    assert df.loc["cbsa:2"].mf_rent_6m < 0 and df.loc["cbsa:2"].rent_vs_peak < 0
    assert asof["mf_rent"] == "2026-11-01" and asof["permits"] == "2025"


def test_run_and_api(conn):
    from datetime import date

    from pipeline import db
    geos = [("cbsa:10000", "cbsa", "10000", "Metro A", None), ("cbsa:10001", "cbsa", "10001", "Metro B", None)]
    db.upsert_geographies(conn, pd.DataFrame(geos, columns=db.GEO_COLUMNS))
    rows = [("pop_total", "cbsa:10000", date(2025, 7, 1), 3e6), ("pop_total", "cbsa:10001", date(2025, 7, 1), 4e5)]
    rows += [("zori_mf", g, date(2025 + (m // 12), m % 12 + 1, 1), 1000.0 + m) for g in ("cbsa:10000", "cbsa:10001") for m in range(0, 23)]
    obs = pd.DataFrame(rows, columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
    rid = db.record_release(conn, source_id="census_pep", dataset="t", digest="y", file_key=None, row_count=len(obs),
                            status="loaded", checks={})
    db.load_observations(conn, rid, obs)
    conn.commit()
    assert mc.run(conn)["metros"] == 2
    with conn.cursor() as cur:
        cur.execute("select public.mm_market_cycle()")
        d = cur.fetchone()[0]
    assert [r["name"] for r in d["rows"]] == ["Metro A", "Metro B"] and d["rows"][0]["mf_rent_12m"] > 0
    assert d["asof"]["mf_rent"] == "2026-11-01"
