import json
from datetime import date

import pandas as pd

from pipeline import db, derive, registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.census_acs import CensusAcsLoader


def test_acs_parse():
    payload = {"county": [["NAME", "B19013_001E", "B19013_001M", "B25064_001E", "B25064_001M", "state", "county"],
                          ["Loudoun", "170000", "2000", "2300", "50", "51", "107"],
                          ["Tiny", "-666666666", "-222222222", "700", "40", "48", "301"]],
               "cbsa": [["NAME", "B19013_001E", "B19013_001M", "metropolitan statistical area/micropolitan statistical area"],
                        ["Austin", "95000", "900", "12420"]]}
    ld = CensusAcsLoader(registry.load().metrics_for("census_acs5"))
    p = ld.parse(RawFile("2024", json.dumps(payload).encode(), "json"))
    v = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("acs_median_hh_income", "county:51107")] == 170000
    assert ("acs_median_hh_income", "county:48301") not in v.index
    assert v[("acs_median_gross_rent", "county:48301")] == 700
    assert v[("acs_median_hh_income", "cbsa:12420")] == 95000


def test_computed_ratios(conn):
    registry.sync_to_db(registry.load(), conn)
    geos = pd.DataFrame([("county:01001", "county", "01001", "A", "01")], columns=db.GEO_COLUMNS)
    db.upsert_geographies(conn, geos)
    rows = []
    for y in range(2015, 2025):
        rows.append(("pop_total", "county:01001", date(y, 7, 1), 10000 + 250 * (y - 2015)))
        rows.append(("permits_units", "county:01001", date(y, 1, 1), 50.0))
        for q in (1, 4, 7, 10):
            rows.append(("qcew_employment", "county:01001", date(y, q, 1), 5000 + 100 * (y - 2015)))
    rows += [("acs_median_hh_income", "county:01001", date(2024, 1, 1), 60000.0),
             ("acs_median_gross_rent", "county:01001", date(2024, 1, 1), 1500.0)]
    obs = pd.DataFrame(rows, columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
    rid = db.record_release(conn, source_id="census_pep", dataset="t-compute", digest="c", file_key=None,
                            row_count=len(obs), status="loaded", checks={})
    db.load_observations(conn, rid, obs)
    conn.commit()
    out = derive.run(conn)
    assert out["residents_per_permit_5y"] and out["rent_to_income_pct"]
    with conn.cursor() as cur:
        cur.execute("""select metric_id, value from core.observation_latest
                       where geo_id = 'county:01001' and period = '2024-01-01'
                         and metric_id in ('residents_per_permit_5y','jobs_per_permit_5y','rent_to_income_pct')""")
        v = dict(cur.fetchall())
    assert v["residents_per_permit_5y"] == 5.0     # 1,250 more people / 250 permits
    assert v["jobs_per_permit_5y"] == 2.0          # 500 more jobs / 250 permits
    assert v["rent_to_income_pct"] == 30.0


def test_acs_shares_by_label():
    labels = {"B25003_001E": "Estimate!!Total:", "B25003_002E": "Estimate!!Total:!!Owner occupied",
              "B25003_003E": "Estimate!!Total:!!Renter occupied",
              "B19001_001E": "Estimate!!Total", "B19001_017E": "Estimate!!Total!!$200,000 or more",   # older style, no colons
              "B08301_001E": "Estimate!!Total:", "B08301_021E": "Estimate!!Total:!!Worked from home",
              "B08301_010E": "Estimate!!Total:!!Public transportation (excluding taxicab):"}
    payload = {"labels": labels,
               "county": [["NAME", "B25003_001E", "B25003_003E", "B19001_001E", "B19001_017E", "B08301_001E", "B08301_021E", "state", "county"],
                          ["A", "1000", "350", "1000", "120", "500", "60", "51", "107"],
                          ["B", "0", "0", "-666666666", "5", "10", "1", "48", "301"]]}
    ld = CensusAcsLoader(registry.load().metrics_for("census_acs5"))
    p = ld.parse(RawFile("2023", json.dumps(payload).encode(), "json"))
    v = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("acs_renter_share", "county:51107")] == 35.0
    assert v[("acs_hh_income_200k_plus_pct", "county:51107")] == 12.0
    assert v[("acs_wfh_pct", "county:51107")] == 12.0
    assert ("acs_renter_share", "county:48301") not in v.index           # zero households: no share
    assert ("acs_hh_income_200k_plus_pct", "county:48301") not in v.index
    assert "acs_bachelors_plus_pct" not in set(p.obs.metric_id)           # table not requested: nothing invented


def test_acs_tract_ids():
    payload = {"labels": {"B25003_001E": "Estimate!!Total:", "B25003_003E": "Estimate!!Total:!!Renter occupied"},
               "tract": [["NAME", "B19013_001E", "B19013_001M", "B25003_001E", "B25003_003E", "state", "county", "tract"],
                         ["Tract 1", "81000", "5000", "800", "200", "48", "453", "000101"]]}
    ld = CensusAcsLoader(registry.load().metrics_for("census_acs5"))
    p = ld.parse(RawFile("tract-2024", json.dumps(payload).encode(), "json"))
    v = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("acs_median_hh_income", "tract:48453000101")] == 81000
    assert v[("acs_renter_share", "tract:48453000101")] == 25.0
    assert str(p.obs.period.iloc[0]) == "2024-01-01"
    assert p.expectations.min_places == {"tract": 70000}


def test_acs_table_joins_chunks_by_place(monkeypatch):
    import pipeline.loaders.census_acs as acs
    monkeypatch.setattr(acs, "CHUNK", 1)

    class R:
        def __init__(self, data): self.data, self.status_code, self.ok, self.text = data, 200, True, json.dumps(data)
        def json(self): return self.data
        def raise_for_status(self): pass

    class S:
        headers: dict = {}
        def get(self, url, params=None, timeout=None):
            col = params["get"].split(",")[1]
            rows = [["01", "001", "1"], ["01", "003", "2"]] if col == "A" else [["01", "003", "20"], ["01", "001", "10"]]
            return R([["NAME", col, "state", "county"]] + [[f"n{c}", v, s, c] for s, c, v in rows])

    ld = acs.CensusAcsLoader([], session=S())
    t = ld._table(2024, {"for": "county:*"}, ["A", "B"])
    got = {r[t[0].index("county")]: (r[t[0].index("A")], r[t[0].index("B")]) for r in t[1:]}
    assert got == {"001": ("1", "10"), "003": ("2", "20")}


def test_acs_insurance_labels_resolve():
    from pipeline.loaders.census_acs import resolve
    ages = ["Under 6 years", "6 to 18 years", "19 to 25 years", "26 to 34 years", "35 to 44 years", "45 to 54 years",
            "55 to 64 years", "65 to 74 years", "75 years and over"]
    labels, i = {"B27002_001E": "Estimate!!Total:"}, 2
    for sex in ("Male", "Female"):
        for a in ages:
            labels[f"B27002_{i:03d}E"] = f"Estimate!!Total:!!{sex}:!!{a}:"
            labels[f"B27002_{i + 1:03d}E"] = f"Estimate!!Total:!!{sex}:!!{a}:!!With private health insurance"
            labels[f"B27002_{i + 2:03d}E"] = f"Estimate!!Total:!!{sex}:!!{a}:!!No private health insurance"
            i += 3
    out, notes = resolve(labels, {"acs_private_ins_pct": 1, "acs_65plus_private_ins_pct": 1})
    assert notes == []
    assert len(out["acs_private_ins_pct"][0]) == 18 and out["acs_private_ins_pct"][1] == ["B27002_001E"]
    assert len(out["acs_65plus_private_ins_pct"][0]) == 4 and len(out["acs_65plus_private_ins_pct"][1]) == 4
