"""FCC tower registry parsing and FCC mobile coverage summary parsing."""
import io
import zipfile
from datetime import date

import pandas as pd

from pipeline import registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.fcc_asr import FccAsrLoader, owner_group, towers
from pipeline.loaders.fcc_bdc_mobile import FccBdcMobileLoader, as_of


def row(n: int, vals: dict[int, str]) -> str:
    return "|".join(vals.get(i, "") for i in range(n))


def asr_zip() -> bytes:
    ra = [row(40, {0: "RA", 3: "1000001", 4: "11", 8: "C", 11: "01/05/2015", 12: "06/30/2015", 24: "MTOWER"}),
          row(40, {0: "RA", 3: "1000002", 4: "12", 8: "C", 11: "03/01/2010", 12: "", 24: "GTOWER"}),
          row(40, {0: "RA", 3: "1000003", 4: "13", 8: "G", 11: "02/01/2025", 24: "MTOWER"}),
          row(40, {0: "RA", 3: "1000004", 4: "14", 8: "C", 11: "01/01/2012", 12: "05/01/2012", 13: "07/01/2020", 24: "LTOWER"})]
    co = [row(20, {0: "CO", 4: u, 5: "T", 6: "34", 7: "3", 8: "0", 9: "N", 11: "118", 12: "15", 13: "0", 14: "W"})
          for u in ("11", "12", "13", "14")]
    en = [row(30, {0: "EN", 4: "11", 5: "O", 6: "L", 8: "L0001", 9: "American Towers LLC"}),
          row(30, {0: "EN", 4: "11", 5: "R", 6: "L", 8: "L0002", 9: "Some Law Firm"}),
          row(30, {0: "EN", 4: "12", 5: "O", 6: "L", 8: "L0001", 9: "CCATT LLC"}),
          row(30, {0: "EN", 4: "13", 5: "O", 6: "L", 8: "L0001", 9: "SBA Towers X LLC"}),
          row(30, {0: "EN", 4: "14", 5: "O", 6: "L", 8: "L0001", 9: "KXYZ Broadcasting"})]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, lines in (("RA.dat", ra), ("CO.dat", co), ("EN.dat", en)):
            z.writestr(name, "\n".join(lines) + "\n")
    return buf.getvalue()


def test_owner_groups():
    assert owner_group("American Towers LLC") == "American Tower"
    assert owner_group("Global Signal Acquisitions IV LLC") == "Crown Castle"
    assert owner_group("SBA 2012 TC Assets, LLC") == "SBA"
    assert owner_group("New Cingular Wireless PCS, LLC") == "Carrier-owned"
    assert owner_group("KXYZ Broadcasting") == "Other owners"


def test_towers_reads_registry():
    t, notes = towers(asr_zip())
    assert notes["type_column"] == 24 and notes["structures"] == 4
    t = t.set_index("usi")
    assert t.loc["11", "owner_group"] == "American Tower" and t.loc["12", "owner_group"] == "Crown Castle"
    assert abs(t.loc["11", "lat"] - 34.05) < 1e-6 and abs(t.loc["11", "lon"] + 118.25) < 1e-6


def test_tower_history(monkeypatch):
    reg = registry.load()
    ld = FccAsrLoader(reg.metrics_for("fcc_asr"))
    monkeypatch.setattr(FccAsrLoader, "counties", lambda self, t: {u: "county:06037" for u in t["usi"]})
    p = ld.parse(RawFile(dataset="r_tower", data=asr_zip(), ext="zip", url="x"))
    o = p.obs.set_index(["metric_id", "period"])["value"]
    # 2014: tower 12 (built by its 2010 approval date) and 14 (built 2012, down 2020)
    assert o[("towers_standing", date(2014, 12, 1))] == 2
    assert o[("towers_standing", date(2015, 12, 1))] == 3
    assert o[("towers_built", date(2015, 12, 1))] == 1
    assert o[("towers_standing", date(2021, 12, 1))] == 2
    assert o[("towers_planned", date(2025, 12, 1))] == 1
    last = max(p.obs.loc[p.obs["metric_id"] == "towers_big3", "period"])
    assert o[("towers_big3", last)] == 2


def test_mobile_summary():
    assert as_of("bdc_us_mobile_broadband_summary_by_geography_20250630_r12172025.zip") == date(2025, 6, 1)
    assert as_of("bdc_us_mobile_broadband_summary_by_geography_J26_24nov2026.zip") == date(2026, 6, 1)
    assert as_of("bdc_us_mobile_broadband_summary_by_geography_D25_10may2026.zip") == date(2025, 12, 1)
    assert as_of("bdc_06_mobile_broadband_summary_by_geography_place_20250630.zip") is None
    csv = pd.DataFrame({
        "area_data_type": ["Total", "Urban", "Total", "Total", "Total"],
        "geography_type": ["County", "County", "State", "National", "CBSA"],
        "geography_id": ["06037", "06037", "06", "99", "31080"],
        "mobilebb_4g_area_st_pct": ["0.99", "1", "0.95", "0.9", "0.98"],
        "mobilebb_5g_spd1_area_st_pct": ["0.80", "1", "0.7", "0.6", "0.75"],
        "mobilebb_5g_spd2_area_st_pct": ["0.50", "1", "0.4", "0.3", "0.45"],
        "mobilebb_5g_spd2_area_iv_pct": ["0.1", "1", "0.1", "0.1", "0.1"]}).to_csv(index=False).encode()
    reg = registry.load()
    ld = FccBdcMobileLoader(reg.metrics_for("fcc_bdc_mobile"))
    p = ld.parse(RawFile(dataset="asof202506", data=csv, ext="csv", url="x"))
    o = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert o[("mobile_5g_area_pct", "county:06037")] == 80.0
    assert o[("mobile_5g_fast_area_pct", "county:06037")] == 50.0
    assert o[("mobile_4g_area_pct", "state:06")] == 95.0
    assert o[("mobile_5g_area_pct", "nation:US")] == 60.0
    assert o[("mobile_5g_area_pct", "cbsa:31080")] == 75.0
    assert set(p.obs["period"]) == {date(2025, 6, 1)}
