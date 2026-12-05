from datetime import date

import pandas as pd

from pipeline import db, derive


def test_metro_totals_need_every_member(conn):
    geos = pd.DataFrame([
        ("county:01001", "county", "01001", "A", "01"), ("county:01003", "county", "01003", "B", "01"),
        ("county:01005", "county", "01005", "C", "01"), ("cbsa:11111", "cbsa", "11111", "M1", None),
        ("cbsa:22222", "cbsa", "22222", "M2", None), ("state:01", "state", "01", "S", "01"),
        ("nation:US", "nation", "US", "US", None)], columns=db.GEO_COLUMNS)
    db.upsert_geographies(conn, geos)
    xw = pd.DataFrame([("county:01001", "cbsa:11111", 1.0, "membership"), ("county:01003", "cbsa:11111", 1.0, "membership"),
                       ("county:01005", "cbsa:22222", 1.0, "membership")], columns=["from_geo", "to_geo", "weight", "method"])
    db.replace_crosswalk(conn, xw, "membership")
    y = date(2024, 1, 1)
    obs = pd.DataFrame([("bea_real_gdp", "county:01001", y, 10.0), ("bea_real_gdp", "county:01003", y, 5.0),
                        ("bea_real_gdp", "county:01005", y, None)], columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
    rid = db.record_release(conn, source_id="bea_regional", dataset="t", digest="x", file_key=None, row_count=3,
                            status="loaded", checks={})
    db.load_observations(conn, rid, obs)
    conn.commit()
    derive.run(conn)
    with conn.cursor() as cur:
        cur.execute("select geo_id, value from core.observation_latest where metric_id='bea_real_gdp' and geo_id like 'cbsa:%'")
        assert dict(cur.fetchall()) == {"cbsa:11111": 15.0}   # cbsa:22222 skipped: its county has no value


def test_flow_metro_totals_count_missing_as_zero(conn):
    test_metro_totals_need_every_member(conn)
    y = date(2024, 1, 1)
    obs = pd.DataFrame([("dod_contracts", "county:01001", y, 7.0)],
                       columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
    rid = db.record_release(conn, source_id="usaspending", dataset="t2", digest="y", file_key=None, row_count=1,
                            status="loaded", checks={})
    db.load_observations(conn, rid, obs)
    conn.commit()
    out = derive.run(conn)
    assert "dod_contracts" in out, out
    with conn.cursor() as cur:
        cur.execute("select geo_id, value from core.observation_latest where metric_id='dod_contracts' and geo_id like 'cbsa:%'")
        assert dict(cur.fetchall()) == {"cbsa:11111": 7.0}
