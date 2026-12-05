import json
from datetime import date

from pipeline import registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.bea_regional import BeaRegionalLoader


def test_bea_parse_units_and_suppression():
    data = [{"GeoFips": "00000", "TimePeriod": "2024", "DataValue": "23,000,000", "UNIT_MULT": "3"},
            {"GeoFips": "36061", "TimePeriod": "2024", "DataValue": "900,123", "UNIT_MULT": "3"},
            {"GeoFips": "36000", "TimePeriod": "2024", "DataValue": "1", "UNIT_MULT": "3"},   # state row in county call
            {"GeoFips": "02063", "TimePeriod": "2024", "DataValue": "(D)", "UNIT_MULT": "3"}]
    raw = RawFile("bea_real_gdp-COUNTY", json.dumps({"BEAAPI": {"Results": {"Data": data}}}).encode(), "json")
    p = BeaRegionalLoader(registry.load().metrics_for("bea_regional")).parse(raw)
    v = dict(zip(p.obs["geo_id"], p.obs["value"]))
    assert v["county:36061"] == 900_123_000
    assert v["nation:US"] == 23_000_000_000
    assert "state:36" not in v
    assert v["county:02063"] is None or v["county:02063"] != v["county:02063"]
    assert set(p.obs["period"]) == {date(2024, 1, 1)}
