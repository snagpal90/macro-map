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


def test_faf_flows_pairs_and_arcs():
    import sys
    from pathlib import Path

    import pandas as pd
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web" / "scripts"))
    from faf_flows import flows, tidy

    zs = {111: {"name": "A", "lon": -87.6, "lat": 41.9, "land": 1}, 481: {"name": "B", "lon": -96.8, "lat": 32.8, "land": 1},
          62: {"name": "C", "lon": -118.2, "lat": 34.0, "land": 1}}
    df = pd.DataFrame([
        (111, 481, 1, 34, 10.0, 500.0), (111, 481, 2, 36, 5.0, 300.0),   # A->B: truck machinery + rail vehicles
        (481, 111, 1, 2, 50.0, 100.0),
        (62, 111, 6, 16, 900.0, 9000.0),                                  # pipeline: dropped
        (62, 62, 1, 43, 99.0, 9999.0),                                    # within one region: dropped
    ], columns=["dms_orig", "dms_dest", "dms_mode", "sctg2", "tons", "value"])
    out = flows(df, zs, 2024)
    assert [(f["properties"]["from"], f["properties"]["to"]) for f in out] == [("A", "B"), ("B", "A")]
    p = out[0]["properties"]
    assert p["value_m"] == 800.0 and p["mode"] == "truck" and p["goods"].startswith("Machinery")
    assert len(out[0]["geometry"]["coordinates"]) == 25
    assert tidy("Chicago-Naperville, IL-IN-WI CFS Area (IL Part)") == "Chicago-Naperville, IL-IN-WI (IL part)"


def test_faa_cargo_links_and_sheet():
    import io

    import pandas as pd

    from pipeline.loaders.faa_cargo import cargo_links, read_cargo
    html = ('<a href="/airports/x/ARP-CY2025-all-cargo-airports.xlsx">a</a>'
            '<a href="/airports/x/arp-CY2025-all-cargo-airports-preliminary.xlsx">b</a>'
            '<a href="https://www.faa.gov/files/cy23_cargo_airports.xlsx">c</a>'
            '<a href="/airports/x/arp-cy2025-all-enplanements.xlsx">d</a>')
    links = cargo_links(html)
    assert set(links) == {2025, 2023} and links[2025].endswith("ARP-CY2025-all-cargo-airports.xlsx")
    rows = [["All-Cargo Airports", None, None, None, None, None],
            ["Rank", "RO", "ST", "Locid", "Airport Name", "CY 25 Landed Weight", "CY 24 Landed Weight"][:6] + [],
            [1, "AL", "AK", "ANC", "Ted Stevens", "20,000,000,000"],
            [2, "SO", "TN", "MEM", "Memphis", "19,000,000,000"],
            [None, None, None, "Total", None, "39,000,000,000"]]
    buf = io.BytesIO()
    pd.DataFrame(rows).to_excel(buf, header=False, index=False)
    df = read_cargo(buf.getvalue(), 2025)
    assert list(df["locid"]) == ["ANC", "MEM"] and df["landed_lbs"].iloc[0] == 20e9
