from datetime import date

from pipeline import registry
from pipeline.loaders.apartment_list import ApartmentListLoader
from pipeline.loaders.base import RawFile


def test_parse_overall_rows_only():
    csv = ("location_name,location_type,location_fips_code,population,state,county,metro,bed_size,2025_09,2025_10\n"
           "United States,National,00000,330000000,,,,overall,1390,1385\n"
           "Austin TX,Metro,12420,2400000,TX,,Austin,overall,1300,1290\n"
           "Austin TX,Metro,12420,2400000,TX,,Austin,1br,1100,1090\n"
           "Travis County,County,48453,1300000,TX,Travis,Austin,overall,1350,\n")
    p = ApartmentListLoader(registry.load().metrics_for("apartment_list", live_only=False)).parse(RawFile("rent-estimates", csv.encode(), "csv"))
    v = p.obs.set_index(["geo_id", "period"])["value"]
    assert v[("cbsa:12420", date(2025, 10, 1))] == 1290
    assert v[("nation:US", date(2025, 9, 1))] == 1390
    assert ("county:48453", date(2025, 10, 1)) not in v.index
    assert len(p.obs) == 5
