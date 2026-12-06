import json

from pipeline import registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.ntad_freight import NtadFreightLoader, is_class_i


def test_part139_class():
    assert is_class_i("I A") and is_class_i("I E") and is_class_i(" I ")
    assert not is_class_i("II B") and not is_class_i("III") and not is_class_i("IV") and not is_class_i(None)


def test_freight_parse_filters():
    payload = {
        "ramps": [{"terminal": f"T{i}", "lon": -90 - i * 0.1, "lat": 35.0} for i in range(25)],
        "ports": [{"portname": "Big", "foreign_": 5_000_000, "lon": -95.0, "lat": 29.7},
                  {"portname": "Small", "foreign_": 10_000, "lon": -90.0, "lat": 30.0}],
        "airports": [{"arpt_id": "AAA", "far_139_type_code": "I E", "lat_decimal": 33.0, "long_decimal": -97.0},
                     {"arpt_id": "BBB", "far_139_type_code": "III", "lat_decimal": 34.0, "long_decimal": -98.0}],
        "edited_ms": [1734380202000],
    }
    ld = NtadFreightLoader(registry.load().metrics_for("ntad_freight"))
    p = ld.parse(RawFile("ntad_points", json.dumps(payload).encode(), "json"))
    assert p.notes["ramps"] == 25
    assert p.notes["ports_1m_foreign_tons"] == 1
    assert p.notes["class_i_airports"] == 1
    assert p.notes["period"] == "2024-12-01"
