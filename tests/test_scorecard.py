import json
from datetime import date

import pandas as pd

from pipeline import db, registry, scorecard


def frame(rows):
    return pd.DataFrame(rows, columns=["geo_id", "period", "value"])


def test_growth_and_level_distributions():
    m = registry.load().metrics["zhvi"]            # pct layer whose level also compares: growth + level
    peers = {f"cbsa:{i}" for i in range(20)}
    y0, y1 = date(2021, 1, 1), date(2026, 1, 1)
    rows = [(f"cbsa:{i}", y0, 100.0) for i in range(20)] + [(f"cbsa:{i}", y1, 100.0 + 5 * i) for i in range(20)]
    rows += [("cbsa:999", y1, 1e9)]               # not a peer: ignored
    out = {(d["stat"], d["years"]): d for d in scorecard.distributions(m, frame(rows), peers, None)}
    assert ("growth", 5) in out and ("level", 0) in out
    lv = out[("level", 0)]
    assert lv["peers"] == 20 and lv["q"][0] == 100.0 and lv["q"][100] == 195.0
    g = out[("growth", 5)]
    assert g["start_period"] == y0 and abs(g["q"][100] - 100 * ((1.95) ** (1 / ((y1 - y0).days / 365.25)) - 1)) < 1e-4
    assert ("growth", 10) not in out               # no data that far back


def test_end_period_ignores_thin_latest_month():
    v = frame([(f"c:{i}", date(2026, 9, 1), 1.0) for i in range(30)] + [("c:0", date(2026, 10, 1), 1.0)])
    assert scorecard.end_period(v) == date(2026, 9, 1)


def test_per1k_flows():
    m = registry.load().metrics["pop_net_domestic_mig"]
    peers = {f"county:{i}" for i in range(12)}
    y = date(2025, 7, 1)
    vals = frame([(f"county:{i}", y, 1000.0 * i) for i in range(12)])
    pop = pd.DataFrame([(f"county:{i}", 2025, 500_000.0) for i in range(12)], columns=["geo_id", "year", "value"])
    d = scorecard.distributions(m, vals, peers, pop)[0]
    assert d["stat"] == "per1k" and d["q"][100] == 22.0


def test_run_and_api(conn):
    geos = [(f"cbsa:{10000 + i}", "cbsa", str(10000 + i), f"Metro {i}", None) for i in range(15)]
    geos.append(("cbsa:99999", "cbsa", "99999", "Small metro", None))
    db.upsert_geographies(conn, pd.DataFrame(geos, columns=db.GEO_COLUMNS))
    rows = []
    for i in range(15):
        for yr in range(2015, 2026):
            rows.append(("pop_total", f"cbsa:{10000 + i}", date(yr, 7, 1), 300_000.0 * (1 + 0.01 * i) ** (yr - 2015)))
    rows += [("pop_total", "cbsa:99999", date(2025, 7, 1), 50_000.0)]
    obs = pd.DataFrame(rows, columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
    rid = db.record_release(conn, source_id="census_pep", dataset="t", digest="x", file_key=None, row_count=len(obs),
                            status="loaded", checks={})
    db.load_observations(conn, rid, obs)
    conn.commit()
    out = scorecard.run(conn)
    assert out["peers"]["cbsa"] == 15                # the 50k metro is below the floor
    with conn.cursor() as cur:
        cur.execute("select public.mm_peer_dist('cbsa', 4)")
        d = cur.fetchone()[0]
    g = [x for x in d["layers"]["pop_total"] if x["stat"] == "growth"]
    assert len(g) == 1 and g[0]["years"] == 5 and g[0]["peers"] == 15   # 4 years -> nearest window, 5
    assert abs(g[0]["q"][100] - 14.0) < 0.05 and abs(g[0]["q"][0]) < 1e-6
    # Screen: same layer, place by place, above a floor the caller picks
    with conn.cursor() as cur:
        cur.execute("select count(*) from core.screen_place where level = 'cbsa'")
        assert cur.fetchone()[0] == 15                # 50k metro is under the 100k screen floor too
        f = [{"metric_id": "pop_total", "stat": "growth", "years": 5, "pct_min": 50}]
        cur.execute("select public.mm_screen('cbsa', 250000, %s::jsonb)", (json.dumps(f),))
        s = cur.fetchone()[0]
        assert s["universe"] == 15 and s["matched"] == 8 and s["filters"][0]["years"] == 5
        assert all(r["vals"][0][1] >= 50 for r in s["rows"]) and s["rows"][0]["name"].startswith("Metro")
        f[0] |= {"pct_min": None, "val_min": 13.5}
        cur.execute("select public.mm_screen('cbsa', 250000, %s::jsonb)", (json.dumps(f),))
        assert cur.fetchone()[0]["matched"] == 1      # only metro 14 grows 14% a year
        cur.execute("select public.mm_screen('cbsa', 400000, '[]'::jsonb)")
        s = cur.fetchone()[0]
        assert s["matched"] == s["universe"] and all(r["pop"] >= 400000 for r in s["rows"])
