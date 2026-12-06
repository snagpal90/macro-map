"""CMS Provider of Services: file picking and county tallies."""
from datetime import date

import pandas as pd

from pipeline.loaders.cms_pos import pick_files, tally


def test_pick_newest_per_year():
    cat = {"dataset": [{"title": "Provider of Services File - Hospital & Non-Hospital Facilities", "distribution": [
        {"downloadURL": "https://x/a.csv", "temporal": "2024-07-01/2024-09-30"},
        {"downloadURL": "https://x/b.csv", "temporal": "2024-10-01/2024-12-31"},
        {"downloadURL": "https://x/c.csv", "temporal": "2025-04-01/2025-06-30"},
        {"accessURL": "https://x/api", "format": "API", "temporal": "2025-04-01/2025-06-30"},
        {"downloadURL": "https://x/old.csv", "temporal": "2010-10-01/2010-12-31"}]}]}
    assert pick_files(cat) == {date(2024, 12, 1): "https://x/b.csv", date(2025, 6, 1): "https://x/c.csv"}


def test_tally_counts_active_acute_and_asc():
    df = pd.DataFrame({
        "PRVDR_CTGRY_CD": ["01", "1", "01", "01", "15", "15"],
        "PRVDR_CTGRY_SBTYP_CD": ["01", "11", "04", "01", None, None],
        "PGM_TRMNTN_CD": ["00", "0", "00", "01", "00", "00"],
        "BED_CNT": ["300", "25", "80", "100", None, None],
        "FIPS_STATE_CD": ["6", "06", "06", "06", "06", "48"],
        "FIPS_CNTY_CD": ["37", "037", "037", "037", "037", "201"]})
    g, notes = tally(df)
    assert notes == {"hospitals": 2, "beds": 325, "asc": 2}
    assert g.loc["county:06037", "hc_hospitals"] == 2 and g.loc["county:06037", "hc_hospital_beds"] == 325
    assert g.loc["county:48201", "hc_asc_count"] == 1


def test_hospitals_systems_and_mm_health(conn):
    import io

    from pipeline.loaders.ahrq_systems import AhrqSystemsLoader, linkage_links
    from pipeline.loaders.base import Context, RawFile
    from pipeline.loaders.cms_pos import CmsPosLoader
    from pipeline import registry

    html = ('<a href="/sites/default/files/wysiwyg/chsp/compendium/chsp-hospital-linkage-2023.csv">x</a>'
            '<a href="/sites/default/files/wysiwyg/chsp/compendium/2023-hospital-linkage-techdoc.pdf">y</a>'
            '<a href="/sites/default/files/wysiwyg/chsp/compendium/chsp-hospital-linkage-2022.xlsx">z</a>')
    assert linkage_links(html) == {2023: "https://www.ahrq.gov/sites/default/files/wysiwyg/chsp/compendium/chsp-hospital-linkage-2023.csv",
                                   2022: "https://www.ahrq.gov/sites/default/files/wysiwyg/chsp/compendium/chsp-hospital-linkage-2022.xlsx"}
    with conn.cursor() as cur:
        cur.execute("""insert into core.geography (geo_id, level, code, name, state_fips) values
                       ('county:06037', 'county', '06037', 'Los Angeles County', '06'),
                       ('cbsa:31080', 'cbsa', '31080', 'Los Angeles-Long Beach-Anaheim, CA', null)""")
        cur.execute("""insert into core.geo_crosswalk (from_geo, to_geo, weight, method)
                       values ('county:06037', 'cbsa:31080', 1, 'membership')""")
    pos = pd.DataFrame({"PRVDR_CTGRY_CD": ["01", "01"], "PRVDR_CTGRY_SBTYP_CD": ["01", "01"], "PGM_TRMNTN_CD": ["00", "00"],
                        "BED_CNT": ["886", "120"], "FIPS_STATE_CD": ["06", "06"], "FIPS_CNTY_CD": ["037", "037"],
                        "PRVDR_NUM": ["050625", "050999"], "FAC_NAME": ["CEDARS-SINAI MEDICAL CENTER", "SMALL HOSPITAL"]})
    buf = io.BytesIO()
    pos.to_csv(buf, index=False)
    ld = CmsPosLoader(registry.load().metrics_for("cms_pos"), context=Context(conn))
    p = ld.parse(RawFile("2025-06", buf.getvalue(), "csv"))
    assert p.write(conn) == 1
    links = pd.DataFrame({"health_sys_id": ["HSI1"] * 1000, "health_sys_name": ["Cedars-Sinai Health System"] * 1000,
                          "ccn": ["050625"] + [f"{i:06d}" for i in range(1, 1000)]})
    a = AhrqSystemsLoader([], context=Context(conn)).parse(RawFile("linkage-2023", links.to_csv(index=False).encode(), "csv"))
    assert a.write(conn) == 1
    with conn.cursor() as cur:
        cur.execute("select public.mm_health('cbsa:31080')")
        h = cur.fetchone()[0]
    assert h["hospitals"] == 2 and h["beds"] == 1006
    assert h["systems"][0]["name"] == "Cedars-Sinai Health System" and h["systems"][1]["independent"] is True
    assert h["largest"][0]["name"] == "Cedars-Sinai Medical Center"


def test_nursing_home_columns_and_period():
    import json

    from pipeline import registry
    from pipeline.loaders.base import RawFile
    from pipeline.loaders.cms_nursing_homes import CmsNursingHomesLoader, pick
    assert pick(["Number of Certified Beds", "x"], "number_of_certified_beds") == "Number of Certified Beds"
    rows = [{"cms_certification_number_ccn": "015009", "number_of_certified_beds": "100",
             "average_number_of_residents_per_day": "80.5", "latitude": "33.5", "longitude": "-86.8",
             "processing_date": "2026-11-01"}]
    p = CmsNursingHomesLoader(registry.load().metrics_for("cms_nursing_homes")).parse(
        RawFile("provider-info", json.dumps(rows).encode(), "json"))
    assert p.notes == {"homes": 1, "placed": 0, "beds": 100, "period": "2026-11-01"}


def test_ma_penetration_zip_and_shares():
    import io
    import zipfile
    from datetime import date

    from pipeline import registry
    from pipeline.loaders.base import RawFile
    from pipeline.loaders.cms_ma import CmsMaLoader, months_wanted, read_penetration
    csv = "State Name,County Name,SSA,FIPS,Eligibles,Enrolled,Penetration\nAlabama,Autauga,01000,1001,\"12,000\",\"6,000\",50.0%\n" \
          "Alabama,Baldwin,01010,1003,40000,16000,40.0%\nPending,Pending,,,10,5,50%\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("State_County_Penetration_MA_2026_11.csv", csv)
    c = read_penetration(buf.getvalue())
    assert list(c["geo_id"]) == ["county:01001", "county:01003"] and c["eligibles"].iloc[0] == 12000
    p = CmsMaLoader(registry.load().metrics_for("cms_ma")).parse(RawFile("2026-11", buf.getvalue(), "zip"))
    o = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert o[("ma_penetration_pct", "state:01")] == 42.3 and o[("ma_enrolled", "nation:US")] == 22000
    w = months_wanted(date(2026, 12, 6))
    assert date(2019, 1, 1) in w and date(2026, 12, 1) in w and date(2024, 12, 1) not in w and len(w) == 24 + 6


def test_hcris_margin_columns():
    from pipeline.loaders.cms_hcris import margins, pick_files
    df = pd.DataFrame({"Provider CCN": ["50625", "10001"], "Fiscal Year End Date": ["12/31/2023", "06/30/2024"],
                       "Net Patient Revenue": ["1,000,000", "500"], "Less Total Operating Expense": ["-900000", "600"]})
    m = margins(df)
    assert list(m["ccn"]) == ["050625", "010001"] and list(m["year"]) == [2023, 2024] and m["opex"].iloc[0] == 900000
    cat = {"dataset": [{"title": "Hospital Provider Cost Report : 2023-07-17", "distribution": [
        {"downloadURL": "https://x/CostReport_2022_Final.csv", "title": "Hospital Provider Cost Report : 2022"}]}]}
    assert pick_files(cat) == {2022: "https://x/CostReport_2022_Final.csv"}
