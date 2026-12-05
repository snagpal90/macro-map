from datetime import date

from pipeline import registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.census_bps import CensusBpsLoader


def test_bps_annual_county():
    head = "Survey,FIPS,FIPS,Region,Division,County,,1-unit,,,2-units,,,3-4 units,,,5+ units\n"
    head += "Date,State,County,Code,Code,Name,Bldgs,Units,Value,Bldgs,Units,Value,Bldgs,Units,Value,Bldgs,Units,Value\n"
    row = "2024,36,061,1,2,New York County,3,3,900,1,2,500,1,4,800,20,1500,400000\n"
    ld = CensusBpsLoader(registry.load().metrics_for("census_bps"))
    p = ld.parse(RawFile("2024", (head + row).encode(), "txt"))
    v = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("permits_units", "county:36061")] == 1509
    assert v[("permits_units_5plus", "county:36061")] == 1500
    assert set(p.obs["period"]) == {date(2024, 1, 1)}
