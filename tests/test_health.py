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
