"""Sites tab: LODES jobs loader, Overture place categories, and the mm_site database call."""
import gzip
import io
import json
from datetime import date

import pandas as pd
import pyarrow as pa
import pytest

from pipeline import db, registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.lodes import FIPS, STATES, LodesLoader, ct_remap, tract_totals
from pipeline.loaders.overture_places import (MIN_ROWS, OverturePlacesLoader, Place, airports, categorise, classify,
                                              in_us_box)


# ---- LODES ----
def lodes_csv(rows):
    head = "w_geocode,C000,CNS09,CNS10,CNS11,CNS12,CNS13,createdate\n"
    body = "".join(f"{g},{c},{a},{b},{d},{e},{f},20250101\n" for g, c, a, b, d, e, f in rows)
    return gzip.compress((head + body).encode())


def test_lodes_blocks_roll_up_to_tracts():
    data = lodes_csv([("130890201001000", 100, 5, 10, 1, 4, 0),   # two blocks in one tract
                      ("130890201001001", 50, 0, 0, 0, 10, 0),
                      ("130890202002000", 7, 0, 0, 0, 0, 0)])
    t = tract_totals(data).set_index("tract")
    assert t.loc["13089020100", "C000"] == 150 and t.loc["13089020100", "office"] == 30
    assert t.loc["13089020200", "C000"] == 7


def test_lodes_parse_tract_and_county():
    reg = registry.load()
    loader = LodesLoader(reg.metrics_for("lodes"))
    csv = "tract,C000,office\n13089020100,150,30\n13089020200,7,0\n13121000100,1000,600\n"
    p = loader.parse(RawFile(dataset="wac-2024", data=csv.encode(), ext="csv"))
    obs = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert obs[("lodes_jobs", "county:13089")] == 157
    assert obs[("lodes_office_jobs", "tract:13121000100")] == 600
    assert set(p.obs["period"]) == {date(2024, 1, 1)}


def test_ct_old_tract_codes_map_to_planning_regions():
    known = ["09110400100", "09120010100", "09120010200", "09130020100", "09140020100"]   # 0201.00 is in two regions
    got = ct_remap(pd.Series(["09003400100", "09001010100", "09009020100", "09120010200", "13089020100", "09001999999"]), known)
    assert list(got) == ["09110400100", "09120010100", "09009020100", "09120010200", "13089020100", "09001999999"]


class FakeCtx:
    def __init__(self, have, loaded, tracts=()):
        self.have, self.loaded, self.tracts = have, loaded, list(tracts)

    def existing_periods(self, _):
        return {date(y, 1, 1) for y in self.have}

    def geo_codes(self, level, with_shape_only=True):
        return self.tracts


class FakeHttp:
    def __init__(self, posted):
        self.posted = posted          # {(state, year)}
        self.calls = []

    def get(self, url, timeout=None):
        st, y = url.rsplit("/", 1)[1].split("_")[0], int(url.rsplit("_", 1)[1][:4])
        self.calls.append((st, y))
        ok = (st, y) in self.posted
        return type("R", (), {"status_code": 200 if ok else 404,
                              "content": lodes_csv([(FIPS[st] + "0010001001000", 10, 1, 0, 0, 0, 0)]) if ok else b""})()


def test_lodes_late_states_get_their_own_year_or_a_stand_in():
    reg = registry.load()
    loader = LodesLoader(reg.metrics_for("lodes"))
    loader.newest_year = lambda: 2024
    # 2024 and 2019 already loaded, without ct (dropped), ak and mi (not posted)
    loaded = {2024: {FIPS[s] for s in STATES} - {"09", "02", "26"}, 2019: {FIPS[s] for s in STATES}}
    loader.ctx = FakeCtx(have={2024, 2019}, loaded=loaded)
    loader._states_loaded = lambda y: loaded.get(y, set())
    loader.http = FakeHttp({("ct", 2024), ("ak", 2023), ("mi", 2022)})
    got = sorted(r.dataset for r in loader.fetch())
    assert got == ["wac-2022-mi", "wac-2023-ak", "wac-2024-ct"]
    assert loader.missing[2024] == ["ak", "mi"]
    # once the stand-ins are loaded they are not fetched again
    loaded[2023], loaded[2022] = {"02"}, {"26"}
    loader.ctx.have |= {2023, 2022}
    loader.http = FakeHttp(set())
    assert loader.fetch() == []


def test_lodes_one_state_parse_remaps_ct():
    reg = registry.load()
    loader = LodesLoader(reg.metrics_for("lodes"))
    loader.ctx = FakeCtx(set(), {}, tracts=["09110400100", "09110400200"])
    csv = "tract,C000,office\n09003400100,150,30\n09003400200,7,0\n"
    p = loader.parse(RawFile(dataset="wac-2024-ct", data=csv.encode(), ext="csv"))
    obs = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert obs[("lodes_jobs", "tract:09110400100")] == 150 and obs[("lodes_jobs", "county:09110")] == 157
    assert p.notes["state"] == "ct" and p.expectations.min_rows == 100


# ---- Overture categories ----
def P(name, tax=None, basic=None, brand=None, conf=0.9):
    return Place(name=name, brand=brand, tax=tax, basic=basic or tax, conf=conf)


@pytest.mark.parametrize("place,expected", [
    (P("Whole Foods Market", "grocery_store", brand="Whole Foods Market"), ("grocery", "premium")),
    (P("Kroger", "grocery_store", brand="Kroger"), ("grocery", "chain")),
    (P("Joe's Deli & Grocery", "grocery_store"), ("grocery", None)),
    (P("Walmart Supercenter", "discount_store"), ("bigbox", "Walmart")),
    (P("Walmart Pharmacy", "pharmacy"), None),                     # a counter inside the store, not the store
    (P("The Home Depot", "hardware_store"), ("bigbox", "Home Depot")),
    (P("Starbucks", "coffee_shop"), ("coffee", None)),
    (P("Chili's", "american_restaurant", basic="restaurant"), ("dining", None)),
    (P("Piedmont Hospital", "hospital"), ("hospital", None)),
    (P("Ashford Animal Hospital", "hospital"), None),
    (P("Montgomery Elementary School", "elementary_school"), ("school", "elementary")),
    (P("Hartsfield-Jackson Atlanta International Airport", "airport"), None),   # airports come from OurAirports
    (P("Dunwoody", "light_rail_and_subway_station", basic="public_transit_facility_or_service"), ("rail", None)),
    (P("Blackburn Park", "park", conf=0.3), None),                 # low confidence
    (P("", "park"), None),
])
def test_classify(place, expected):
    assert classify(place) == expected


def test_airports():
    csv = ('"id","ident","type","name","latitude_deg","longitude_deg","iso_country","scheduled_service","iata_code"\n'
           '1,"KLGA","large_airport","LaGuardia Airport",40.77,-73.87,"US","yes","LGA"\n'
           '2,"KPDK","medium_airport","DeKalb Peachtree Airport",33.87,-84.30,"US","yes","PDK"\n'
           '3,"00A","heliport","Total RF Heliport",40.07,-74.93,"US","no",""\n'
           '4,"CYYZ","large_airport","Toronto Pearson",43.68,-79.63,"CA","yes","YYZ"\n')
    a = airports(csv.encode())
    assert list(a["name"]) == ["LaGuardia Airport (LGA)", "DeKalb Peachtree Airport (PDK)"]
    assert list(a["flag"]) == ["large", "medium"]


def test_us_box():
    assert in_us_box(-84.4, -84.3, 33.9, 34.0)        # Atlanta
    assert in_us_box(-158.0, -157.8, 21.3, 21.4)      # Honolulu
    assert not in_us_box(2.2, 2.4, 48.8, 48.9)        # Paris


def raw_table(rows):
    return pa.Table.from_pylist([{
        "names": {"primary": n}, "brand": {"names": {"primary": b}}, "taxonomy": {"primary": tax},
        "basic_category": tax, "confidence": 0.9, "operating_status": status,
        "bbox": {"xmin": lon, "ymin": lat}, "addresses": [{"country": c}] if c else []}
        for n, b, tax, status, lon, lat, c in rows])


def test_categorise_filters_country_status_and_names():
    t = raw_table([
        ("Trader Joe's", "Trader Joe's", "grocery_store", "open", -84.35, 33.92, "US"),
        ("Tim Hortons", None, "coffee_shop", "open", -79.38, 43.65, "CA"),        # Toronto: dropped
        ("Old Mall", None, "shopping_mall", "permanently_closed", -84.3, 33.9, "US"),
        ("Starbucks", "Starbucks", "coffee_shop", None, -84.36, 33.93, None),     # no address, inside the US box
    ])
    df = categorise(t)
    assert list(df["cat"]) == ["grocery", "coffee"]
    assert df.loc[1, "name"] is None                                            # coffee shops are only counted
    assert df.loc[0, "flag"] == "premium"


def test_parse_refuses_tiny_extract():
    df = pd.DataFrame({"cat": ["park"], "flag": [None], "name": ["x"], "conf": [0.9], "lon": [-84.0], "lat": [33.0]})
    buf = io.BytesIO()
    df.to_parquet(buf)
    with pytest.raises(ValueError, match="US places"):
        OverturePlacesLoader([]).parse(RawFile(dataset="2026-12-16.0", data=buf.getvalue(), ext="parquet"))
    assert MIN_ROWS > 1


# ---- mm_site ----
MI = 1609.344


def offset(lat, lon, north_mi=0.0, east_mi=0.0):
    """A point some miles north/east of (lat, lon); fine for the few-mile distances used here."""
    import math
    return lat + north_mi * MI / 111_320, lon + east_mi * MI / (111_320 * math.cos(math.radians(lat)))


OWNER = "00000000-0000-0000-0000-00000000000a"


def as_user(conn, sub, owner=False):
    with conn.cursor() as cur:
        if owner:
            cur.execute("insert into core.app_owner (user_id) values (%s) on conflict do nothing", (sub,))
        cur.execute("select set_config('request.jwt.claims', %s, false)", (json.dumps({"sub": sub, "email": "me@x"}),))
    conn.commit()


def test_mm_site(conn):
    as_user(conn, OWNER, owner=True)
    lat0, lon0 = 33.92, -84.34
    tracts = {"13089000001": 1.0, "13089000002": 4.0, "13089000003": 8.0, "13089000004": 12.0}   # miles east
    with conn.cursor() as cur:
        cur.execute("""insert into core.geography (geo_id, level, code, name, state_fips, geom, centroid) values
                       ('state:13', 'state', '13', 'Georgia', '13', null, null),
                       ('cbsa:12060', 'cbsa', '12060', 'Atlanta Metro', null, null, null),
                       ('county:13089', 'county', '13089', 'DeKalb County, Georgia', '13',
                        st_multi(st_makeenvelope(-85, 33, -83, 35, 4326)), st_setsrid(st_makepoint(-84, 34), 4326))""")
        for code, mi in tracts.items():
            la, lo = offset(lat0, lon0, east_mi=mi)
            cur.execute("""insert into core.geography (geo_id, level, code, name, state_fips, centroid)
                           values (%s, 'tract', %s, %s, '13', st_setsrid(st_makepoint(%s, %s), 4326))""",
                        (f"tract:{code}", code, f"Tract {code}", lo, la))
        cur.execute("insert into core.geo_crosswalk values ('county:13089', 'cbsa:12060', 1, 'membership')")
        # places: a premium grocer 2 mi north, a Target 4 mi north, 3 restaurants within 1 mi, a far park
        for cat, flag, name, n_mi in [("grocery", "premium", "Whole Foods Market", 2), ("grocery", None, "Corner Deli", 0.5),
                                      ("bigbox", "Target", "Target", 4), ("dining", None, None, 0.2),
                                      ("dining", None, None, 0.4), ("dining", None, None, 0.9), ("park", None, "Far Park", 11)]:
            la, lo = offset(lat0, lon0, north_mi=n_mi)
            cur.execute("insert into core.poi (cat, flag, name, conf, geom) values (%s, %s, %s, 0.9, st_setsrid(st_makepoint(%s, %s), 4326))",
                        (cat, flag, name, lo, la))
    conn.commit()
    pop = {"13089000001": (1000, 900), "13089000002": (3000, 3000), "13089000003": (2000, 2100), "13089000004": (9999, 9999)}
    inc = {"13089000001": 100_000, "13089000002": 50_000, "13089000003": 80_000, "13089000004": 1}
    rows = []
    for code, (p1, p0) in pop.items():
        rows += [("acs_pop", f"tract:{code}", date(2024, 1, 1), float(p1)), ("acs_pop", f"tract:{code}", date(2022, 1, 1), float(p0)),
                 ("acs_median_hh_income", f"tract:{code}", date(2024, 1, 1), float(inc[code]))]
    obs = pd.DataFrame(rows, columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
    rid = db.record_release(conn, source_id="census_acs5", dataset="t", digest="x", file_key=None, row_count=len(obs),
                            status="loaded", checks={})
    db.load_observations(conn, rid, obs)
    with conn.cursor() as cur:
        cur.execute("select core.refresh_coverage()")
        cur.execute("select public.mm_site(%s, %s, null)", (lat0, lon0))
        s = cur.fetchone()[0]
    assert s["tract"] == "tract:13089000001" and s["county"] == "county:13089" and s["cbsa"] == "cbsa:12060"
    assert s["state"] == "state:13" and s["names"]["cbsa:12060"] == "Atlanta Metro"
    rings = {r["miles"]: r for r in s["rings"]}
    assert rings[3]["tracts"] == 1 and rings[5]["tracts"] == 2 and rings[10]["tracts"] == 3
    assert rings[5]["values"]["acs_pop"]["value"] == 4000
    assert rings[10]["values"]["acs_pop"]["same_start"] == 6000 and rings[10]["values"]["acs_pop"]["same_end"] == 6000
    # population-weighted income over the 5-mile ring: (1000*100k + 3000*50k) / 4000
    assert abs(rings[5]["values"]["acs_median_hh_income"]["value"] - 62_500) < 1e-6
    assert s["ring_periods"]["acs_pop"] == {"start": "2022-01-01", "end": "2024-01-01"}
    counts = {(c[0], c[1]): c[2:] for c in s["poi_counts"]}
    assert counts[("dining", None)] == [3, 3, 3]
    assert counts[("grocery", "premium")] == [1, 1, 1] and counts[("bigbox", "Target")] == [0, 1, 1]
    assert ("park", None) not in counts                                    # 11 miles out
    near = [(n["cat"], n["name"]) for n in s["poi_near"]]
    assert ("grocery", "Whole Foods Market") in near and ("grocery", "Corner Deli") not in near   # unbranded grocers: counted, not listed
    assert all(n["cat"] != "dining" for n in s["poi_near"])
    wf = next(n for n in s["poi_near"] if n["name"] == "Whole Foods Market")
    assert abs(wf["mi"] - 2) < 0.02
    # jobs: tract 2's state hasn't posted 2024, so it counts with its 2023 value, and the ring says so
    jobs = [("lodes_jobs", "tract:13089000001", date(2024, 1, 1), 500.0), ("lodes_jobs", "tract:13089000001", date(2019, 1, 1), 400.0),
            ("lodes_jobs", "tract:13089000002", date(2023, 1, 1), 300.0), ("lodes_jobs", "tract:13089000002", date(2019, 1, 1), 200.0)]
    jobs = pd.DataFrame(jobs, columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
    rid = db.record_release(conn, source_id="lodes", dataset="t", digest="j", file_key=None, row_count=len(jobs),
                            status="loaded", checks={})
    db.load_observations(conn, rid, jobs)
    with conn.cursor() as cur:
        cur.execute("select core.refresh_coverage()")
        cur.execute("select public.mm_site(%s, %s, null)", (lat0, lon0))
        j = {r["miles"]: r for r in cur.fetchone()[0]["rings"]}[5]["values"]["lodes_jobs"]
    assert j["value"] == 800 and j["oldest"] == "2023-01-01"
    assert j["same_start"] == 600 and j["same_end"] == 800
    # the geocoder's tract wins over the nearest centre
    with conn.cursor() as cur:
        cur.execute("select public.mm_site(%s, %s, '13089000002')", (lat0, lon0))
        assert cur.fetchone()[0]["tract"] == "tract:13089000002"


def test_places_freshness_uses_last_release(conn):
    with conn.cursor() as cur:
        cur.execute("select stale from core.source_freshness where source_id = 'overture_places'")
        assert cur.fetchone()[0] is True                     # nothing loaded yet
    db.record_release(conn, source_id="overture_places", dataset="2026-12-16.0", digest="p", file_key=None,
                      row_count=1, status="loaded", checks={})
    with conn.cursor() as cur:
        cur.execute("select stale, latest_period from core.source_freshness where source_id = 'overture_places'")
        stale, latest = cur.fetchone()
    assert stale is False and latest == date.today()
