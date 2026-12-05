import json
from datetime import date

from pipeline import registry
from pipeline.loaders.base import Context, RawFile
from pipeline.loaders.hifld_grid import HifldGridLoader, vintage

import pandas as pd


def test_grid_distances(conn):
    with conn.cursor() as cur:
        cur.execute("delete from core.geography where level = 'county'")
        cur.execute("""insert into core.geography (geo_id, level, code, name, geom) values
            ('county:51107','county','51107','Loudoun', st_multi(st_makeenvelope(-78,38.8,-77.3,39.4,4326))),
            ('county:51059','county','51059','Fairfax', st_multi(st_makeenvelope(-77.3,38.6,-77.0,39.0,4326)))
            on conflict (geo_id) do update set geom = excluded.geom, centroid = null""")
    ms = 1_650_000_000_000  # 2022
    subs = [
        {"NAME": "A", "MAX_VOLT": 500, "STATUS": "IN SERVICE", "LATITUDE": 39.1, "LONGITUDE": -77.65, "VAL_DATE": ms},
        {"NAME": "B", "MAX_VOLT": 230, "STATUS": "IN SERVICE", "LATITUDE": 38.8, "LONGITUDE": -77.15, "VAL_DATE": ms},
        {"NAME": "C", "MAX_VOLT": 230, "STATUS": "NOT AVAILABLE", "LATITUDE": 38.8, "LONGITUDE": -77.16, "VAL_DATE": ms},
    ]
    ld = HifldGridLoader(registry.load().metrics_for("hifld_grid"), context=Context(conn))
    p = ld.parse(RawFile(dataset="substations_230kv", data=json.dumps(subs).encode(), ext="json"))
    v = {(r.metric_id, r.geo_id): r.value for r in p.obs.itertuples()}
    assert set(p.obs["period"]) == {date(2022, 1, 1)}
    assert v[("grid_hv_subs", "county:51107")] == 1 and v[("grid_hv_subs", "county:51059")] == 1
    assert v[("grid_hv_sub_km", "county:51107")] < 3          # substation A sits near Loudoun's center
    assert v[("grid_hv_sub_km", "county:51059")] < 3          # B near Fairfax's center
    assert v[("grid_ehv_sub_km", "county:51059")] > 30         # nearest 345+ is A, in Loudoun
    assert p.notes["points_230kv"] == 2


def test_vintage_fallback():
    assert vintage(pd.DataFrame({"name": ["x"]})) == date(2022, 1, 1)


def test_grid_line_ends(conn):
    with conn.cursor() as cur:
        cur.execute("""insert into core.geography (geo_id, level, code, name, geom) values
            ('county:51107','county','51107','Loudoun', st_multi(st_makeenvelope(-78,38.8,-77.3,39.4,4326)))
            on conflict (geo_id) do update set geom = excluded.geom""")
    # one 500 kV line ending in Loudoun twice-ish (two ends within 500 m merge) and one far away
    lines = [[500, -77.65, 39.1, -77.651, 39.101], [230, -100.0, 40.0, -100.5, 40.5]]
    ld = HifldGridLoader(registry.load().metrics_for("hifld_grid"), context=Context(conn))
    p = ld.parse(RawFile(dataset="grid_230kv", data=json.dumps({"subs": [], "lines": lines}).encode(), ext="json"))
    v = {(r.metric_id, r.geo_id): r.value for r in p.obs.itertuples()}
    assert p.notes["line_end_points"] == 3
    assert v[("grid_hv_subs", "county:51107")] == 1
    assert set(p.obs["period"]) == {date(2021, 12, 1)}
