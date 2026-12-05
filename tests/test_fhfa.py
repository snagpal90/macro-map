import io
from datetime import date

import pandas as pd

from pipeline import registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.fhfa_hpi import FhfaHpiLoader


def _xlsx(rows):
    buf = io.BytesIO()
    pd.DataFrame(rows).to_excel(buf, header=False, index=False)
    return buf.getvalue()


def test_annual_county_with_notes_above_header():
    rows = [["FHFA annual HPI", None, None, None, None, None],
            ["Note: developmental", None, None, None, None, None],
            ["State", "Abbreviation", "County", "FIPS code", "Year", "HPI"],
            ["New York", "NY", "New York", "36061", "2024", "512.3"],
            ["New York", "NY", "New York", "36061", "2025", "530.1"],
            ["New York", "NY", "Kings", "36047", "2025", "."]]
    ld = FhfaHpiLoader(registry.load().metrics_for("fhfa_hpi"))
    p = ld.parse(RawFile("annual-county", _xlsx(rows), "xlsx"))
    v = p.obs.set_index(["geo_id", "period"])["value"]
    assert v[("county:36061", date(2025, 1, 1))] == 530.1
    assert pd.isna(v[("county:36047", date(2025, 1, 1))])


def test_quarterly_metro():
    csv = "Abilene TX,10180,2025,1,250.5,1.2\nAbilene TX,10180,2025,2,252.0,1.2\n"
    ld = FhfaHpiLoader(registry.load().metrics_for("fhfa_hpi"))
    p = ld.parse(RawFile("quarterly-cbsa", csv.encode(), "csv"))
    assert list(p.obs["period"]) == [date(2025, 1, 1), date(2025, 4, 1)]
    assert set(p.obs["geo_id"]) == {"cbsa:10180"}
