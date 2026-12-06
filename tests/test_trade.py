"""Census imports by port: name matching, trailing-12 sums and the country/product mix."""
import json
from datetime import date

import pandas as pd

from pipeline.loaders.base import RawFile
from pipeline.loaders.census_trade import CensusTradeLoader, is_country, match_cbsa, port_city_state
from pipeline import registry

CBSAS = [("31080", "Los Angeles-Long Beach-Anaheim, CA"), ("19100", "Dallas-Fort Worth-Arlington, TX"),
         ("47900", "Washington-Arlington-Alexandria, DC-VA-MD-WV"), ("29700", "Laredo, TX")]


def test_port_names_match_metros():
    assert port_city_state("Dallas-Fort Worth, TX") == (["dallas", "fort worth"], "TX")
    assert match_cbsa("Long Beach, CA", CBSAS) == "31080"
    assert match_cbsa("Laredo, TX", CBSAS) == "29700"
    assert match_cbsa("Dallas-Fort Worth, TX", CBSAS) == "19100"
    assert match_cbsa("Alexandria, VA", CBSAS) == "47900"
    assert match_cbsa("Long Beach, NY", CBSAS) is None
    assert match_cbsa("Low Volume Ports", CBSAS) is None


def test_country_codes():
    assert is_country("5700") and not is_country("-") and not is_country("0003") and not is_country("5XXX")


def _loader():
    return CensusTradeLoader(registry.load().metrics_for("census_trade"))


def test_trailing_twelve_and_mix():
    hdr = ["PORT", "PORT_NAME", "GEN_VAL_MO", "CNT_VAL_MO", "AIR_VAL_MO", "VES_WGT_MO", "time"]
    totals = {}
    for i in range(14):   # 2025-01 .. 2026-02, LA gets 100 a month, Laredo 10
        y, m = 2025 + (i // 12), i % 12 + 1
        t = f"{y}-{m:02d}"
        totals[t] = [hdr[:-1], ["2704", "Los Angeles, CA", "100", "80", "0", "5000", ], ["2304", "Laredo, TX", "10", "0", "0", "0"]]
    mixh = ["PORT", "CTY_CODE", "CTY_NAME", "GEN_VAL_YR", "time"]
    mix = {
        "country|2026-02": [mixh[:-1], ["2704", "5700", "CHINA", "150"], ["2704", "-", "TOTAL", "200"], ["2704", "5XXX", "ASIA", "200"]],
        "country|2025-12": [mixh[:-1], ["2704", "5700", "CHINA", "900"]],
        "country|2025-02": [mixh[:-1], ["2704", "5700", "CHINA", "160"]],
        "product|2026-02": [["PORT", "I_COMMODITY", "I_COMMODITY_SDESC", "GEN_VAL_YR"], ["2704", "85", "ELECTRICAL MACHINERY", "70"]],
    }
    raw = RawFile(dataset="porths", data=json.dumps({"last": "2026-02", "totals": totals, "mix": mix}).encode(), ext="json")
    ld = _loader()
    p = ld.parse(raw)
    o = p.obs
    nat = o[(o.metric_id == "trade_imports_12m_usd") & (o.geo_id == "nation:US")].sort_values("period")
    assert list(nat["period"]) == [date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1)]
    assert nat["value"].iloc[-1] == 1320
    ca = o[(o.metric_id == "trade_vessel_tons_12m") & (o.geo_id == "state:06")]
    assert ca["value"].iloc[-1] == 60   # 12 * 5,000 kg = 60 t
    m = ld.build_mix(mix, "2026-02")
    china = m[(m.kind == "country")]
    assert list(china["code"]) == ["5700"] and china["value_usd"].iloc[0] == 150 + 900 - 160
    assert m[m.kind == "product"]["value_usd"].iloc[0] == 70   # no prior-year data: YTD only


def test_ports_saved_and_mm_trade(conn):
    from pipeline.loaders.base import Context
    with conn.cursor() as cur:
        cur.execute("""insert into core.geography (geo_id, level, code, name) values
                       ('cbsa:31080', 'cbsa', '31080', 'Los Angeles-Long Beach-Anaheim, CA'),
                       ('state:06', 'state', '06', 'California'), ('nation:US', 'nation', 'US', 'United States')""")
    hdr = ["PORT", "PORT_NAME", "GEN_VAL_MO", "CNT_VAL_MO", "AIR_VAL_MO", "VES_WGT_MO"]
    totals = {f"2025-{m:02d}": [hdr, ["2704", "Los Angeles, CA", "100", "80", "0", "5000"]] for m in range(1, 13)}
    mix = {"country|2025-12": [["PORT", "CTY_CODE", "CTY_NAME", "GEN_VAL_YR"], ["2704", "5700", "CHINA", "900"],
                               ["2704", "5880", "JAPAN", "300"]],
           "product|2025-12": [["PORT", "I_COMMODITY", "I_COMMODITY_SDESC", "GEN_VAL_YR"], ["2704", "85", "ELECTRICAL", "700"]]}
    ld = CensusTradeLoader(registry.load().metrics_for("census_trade"), context=Context(conn))
    p = ld.parse(RawFile("porths", json.dumps({"last": "2025-12", "totals": totals, "mix": mix}).encode(), "json"))
    assert p.notes["ports_matched_to_metro"] == 1
    with conn.cursor() as cur:
        cur.execute("select public.mm_trade('cbsa:31080')")
        t = cur.fetchone()[0]
    assert t["total"] == 1200 and t["countries"][0]["name"] == "CHINA" and t["products"][0]["value"] == 700
    assert t["ports"][0]["name"] == "Los Angeles, CA"
