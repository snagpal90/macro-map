from datetime import date

from pipeline import registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.zillow import ZillowLoader, metro_key


def test_metro_key_matches_cbsa_titles():
    assert metro_key("New York-Newark-Jersey City, NY-NJ") == metro_key("New York, NY")
    assert metro_key("Dallas-Fort Worth-Arlington, TX") == metro_key("Dallas, TX")
    assert metro_key("Louisville/Jefferson County, KY-IN") == metro_key("Louisville, KY")


def test_county_parse():
    csv = ("RegionID,SizeRank,RegionName,RegionType,StateName,State,Metro,StateCodeFIPS,MunicipalCodeFIPS,2025-09-30,2025-10-31\n"
           "1,0,New York County,county,NY,NY,New York,36,61,4500,4510\n"
           "2,1,Kings County,county,NY,NY,New York,36,47,,3300\n")
    ld = ZillowLoader(registry.load().metrics_for("zillow"))
    p = ld.parse(RawFile("zori-county", csv.encode(), "csv"))
    v = p.obs.set_index(["geo_id", "period"])["value"]
    assert v[("county:36061", date(2025, 10, 1))] == 4510
    assert ("county:36047", date(2025, 9, 1)) not in v.index
