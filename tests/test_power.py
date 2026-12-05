import io
import json
from datetime import date

import pandas as pd

from pipeline import registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.census_cbp import CensusCbpLoader
from pipeline.loaders.eia_860m import Eia860mLoader, find_links

COLS = ["Entity ID", "Entity Name", "Plant ID", "Plant Name", "Plant State", "County", "Generator ID",
        "Nameplate Capacity (MW)", "Technology", "Planned Retirement Year", "Latitude", "Longitude"]


def sheet(rows):
    return pd.DataFrame([["Title row"] + [None] * (len(COLS) - 1), [None] * len(COLS), COLS] + rows)


def workbook():
    op = sheet([[1, "U", 100, "A", "TX", "Harris", "G1", 500, "Natural Gas Fired Combined Cycle", None, 29.7, -95.3],
                [1, "U", 100, "A", "TX", "Harris", "G2", 250, "Natural Gas Fired Combustion Turbine", 2030, 29.7, -95.3],
                [2, "V", 200, "B", "VA", "Loudoun", "S1", 80, "Solar Photovoltaic", None, 39.0, -77.5]])
    pl = sheet([[2, "V", 300, "C", "VA", "Loudoun", "B1", 120, "Batteries", None, 39.1, -77.6],
                [3, "W", 400, "D", "TX", "Harris", "N1", 900, "Nuclear", None, 29.8, -95.2]])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as xw:
        op.to_excel(xw, sheet_name="Operating", header=False, index=False)
        pl.to_excel(xw, sheet_name="Planned", header=False, index=False)
    return buf.getvalue()


class FakeEia(Eia860mLoader):
    def counties_for(self, plants):
        return {"100": "county:48201", "400": "county:48201", "200": "county:51107", "300": "county:51107"}


def test_eia_parse():
    ld = FakeEia(registry.load().metrics_for("eia_860m"))
    p = ld.parse(RawFile("2026-10", workbook(), "xlsx"))
    v = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("power_capacity_mw", "county:48201")] == 750
    assert v[("power_capacity_mw", "county:51107")] == 80
    assert v[("power_planned_mw", "county:48201")] == 900
    assert v[("power_planned_fast_mw", "county:51107")] == 120
    assert ("power_planned_fast_mw", "county:48201") not in v.index    # nuclear isn't "fast"
    assert v[("power_retiring_mw", "county:48201")] == 250
    assert set(p.obs["period"]) == {date(2026, 10, 1)}


def test_eia_links():
    html = '<a href="xls/october_generator2026.xlsx">Oct</a> <a href="/electricity/data/eia860m/archive/xls/december_generator2019.xlsx">'
    links = find_links(html)
    assert links[date(2026, 10, 1)] == "https://www.eia.gov/electricity/data/eia860m/xls/october_generator2026.xlsx"
    assert links[date(2019, 12, 1)].endswith("/archive/xls/december_generator2019.xlsx")
    ld = Eia860mLoader(registry.load().metrics_for("eia_860m"))
    assert ld.wanted(links) == [date(2026, 10, 1)]


def test_cbp_parse():
    payload = {"county": [["ESTAB", "EMP", "NAME", "NAICS2017", "state", "county"],
                          ["120", "8000", "Loudoun County, Virginia", "518210", "51", "107"],
                          ["3", "0", "Somewhere", "518210", "48", "001"]],
               "state": [["ESTAB", "EMP", "NAME", "NAICS2017", "state"], ["900", "40000", "Virginia", "518210", "51"]]}
    ld = CensusCbpLoader(registry.load().metrics_for("census_cbp"))
    p = ld.parse(RawFile("2023", json.dumps(payload).encode(), "json"))
    v = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("dc_estabs", "county:51107")] == 120 and v[("dc_jobs", "state:51")] == 40000
    assert v[("dc_estabs", "county:48001")] == 3 and ("dc_jobs", "county:48001") not in v.index


def test_eia_points_to_counties(conn):
    from pipeline.loaders.base import Context
    with conn.cursor() as cur:
        cur.execute("""insert into core.geography (geo_id, level, code, name, geom) values
            ('county:51107','county','51107','Loudoun', st_multi(st_makeenvelope(-78,38.8,-77.3,39.4,4326)))
            on conflict (geo_id) do update set geom = excluded.geom""")
    ld = Eia860mLoader(registry.load().metrics_for("eia_860m"), context=Context(conn))
    got = ld.counties_for(pd.DataFrame({"pid": ["200", "999"], "lat": [39.0, 10.0], "lon": [-77.5, 10.0]}))
    assert got == {"200": "county:51107"}


def test_queues_parse():
    from pipeline.loaders.lbnl_queues import LbnlQueuesLoader
    cols = ["q_id", "q_status", "q_date", "wd_date", "on_date", "county_1", "county_2", "state", "type_clean", "mw1", "fips_codes"]
    rows = [
        ["1", "active", "2020-03-01", None, None, "Loudoun", None, "VA", "Battery", "200", "51107"],
        ["2", "withdrawn", "2019-05-01", "2022-06-01", None, "Harris", "Fort Bend", "TX", "Gas", "400", "48201, 48157"],
        ["3", "operational", "2015-01-01", None, "2018-07-01", "Harris", None, "TX", "Solar", "100", "48201"],
        ["4", "active", "2024-02-01", None, None, "Harris", None, "TX", "Gas", "300", None],
    ]
    data = pd.DataFrame([["Codebook title"] + [None] * (len(cols) - 1), cols] + rows)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as xw:
        pd.DataFrame([["readme"]]).to_excel(xw, sheet_name="Readme", header=False, index=False)
        data.to_excel(xw, sheet_name="data", header=False, index=False)

    class L(LbnlQueuesLoader):
        def county_lookup(self):
            return {("48", "harris"): "county:48201"}

    ld = L(registry.load().metrics_for("lbnl_queues"))
    p = ld.parse(RawFile("thru2025", buf.getvalue(), "xlsx"))
    v = p.obs.set_index(["metric_id", "geo_id", "period"])["value"]
    assert v[("ix_active_mw", "county:51107", date(2020, 12, 1))] == 200
    assert v[("ix_active_storage_mw", "county:51107", date(2025, 12, 1))] == 200
    assert v[("ix_active_mw", "county:48201", date(2021, 12, 1))] == 200          # half of project 2
    assert v[("ix_active_mw", "county:48201", date(2016, 12, 1))] == 100          # project 3 before it went live
    assert v[("ix_active_gas_mw", "county:48201", date(2025, 12, 1))] == 300      # project 4, matched by name
    assert v[("ix_withdrawn_pct", "county:48201", date(2025, 12, 1))] == 33.3     # 200 of 600 MW
    assert p.notes["placed_in_county_share"] == 1.0
