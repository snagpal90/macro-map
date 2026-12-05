import json
from datetime import date

from pipeline import registry
from pipeline.loaders import LOADERS
from pipeline.loaders.base import RawFile
from pipeline.loaders.defense import DefenseJobsLoader, DodContractsLoader, current_fy

HEAD = "area_fips,own_code,industry_code,agglvl_code,size_code,year,qtr,disclosure_code,annual_avg_estabs,annual_avg_emplvl"


def test_defense_jobs_parse():
    rows = [
        "US000,5,336414,18,0,2024,A,,300,60000",
        "04000,5,336414,58,0,2024,A,,20,12000",
        "04019,5,336414,78,0,2024,A,,5,9000",      # Pima County: missiles
        "04019,5,334511,78,0,2024,A,,3,1500",
        "40143,5,336411,78,0,2024,A,N,4,0",         # Tulsa: aircraft hidden
        "40143,5,336413,78,0,2024,A,,9,2100",
        "48029,5,336992,78,0,2024,A,N,1,0",         # only hidden: jobs missing, estabs kept
        "C4606,5,336414,48,0,2024,A,,6,9500",
        "04019,0,336414,78,0,2024,A,,5,9000",       # all ownerships: ignored
    ]
    ld = DefenseJobsLoader(registry.load().metrics_for("bls_qcew_defense"))
    p = ld.parse(RawFile("2024", ("\n".join([HEAD] + rows) + "\n").encode(), "csv"))
    v = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("defense_mfg_jobs", "county:04019")] == 10500
    assert v[("defense_mfg_jobs", "county:40143")] == 2100
    assert ("defense_mfg_jobs", "county:48029") not in v.index
    assert v[("defense_mfg_estabs", "county:48029")] == 1
    assert v[("defense_mfg_estabs", "county:40143")] == 13
    assert v[("defense_mfg_jobs", "cbsa:46060")] == 9500
    assert set(p.obs["period"]) == {date(2024, 1, 1)}
    assert p.obs["value"].notna().all()


def test_dod_contracts_parse():
    payload = {"state": [{"shape_code": "VA", "aggregated_amount": 5.5e10}, {"shape_code": "ZZ", "aggregated_amount": 1}],
               "county": [{"shape_code": "51059", "aggregated_amount": 1.2e10},
                          {"shape_code": "40143", "aggregated_amount": 3.1e8},
                          {"shape_code": "51000", "aggregated_amount": 9}]}
    ld = DodContractsLoader(registry.load().metrics_for("usaspending"))
    p = ld.parse(RawFile("dod_contracts-fy2024", json.dumps(payload).encode(), "json"))
    v = p.obs.set_index("geo_id")["value"]
    assert v["state:51"] == 5.5e10 and v["county:40143"] == 3.1e8
    assert "county:51000" not in v.index and len(v) == 3
    assert set(p.obs["metric_id"]) == {"dod_contracts"} and set(p.obs["period"]) == {date(2024, 1, 1)}


def test_fiscal_year():
    assert current_fy(date(2026, 12, 5)) == 2027
    assert current_fy(date(2026, 9, 30)) == 2026
    ld = DodContractsLoader(registry.load().metrics_for("usaspending"))
    assert ld.wanted_fys(date(2026, 12, 5))[-1] == 2026


def test_registered():
    assert "bls_qcew_defense" in LOADERS and "usaspending" in LOADERS
