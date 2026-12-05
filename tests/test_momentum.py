import json
from datetime import date
from pathlib import Path

from pipeline import registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.bls_ces import BlsCesLoader, sid, sid_to_geo
from pipeline.loaders.indeed import IndeedLoader
from pipeline.loaders.realtor import RealtorLoader

FX = Path(__file__).parent / "fixtures"


def test_realtor_metro():
    ld = RealtorLoader(registry.load().metrics_for("realtor"))
    p = ld.parse(RawFile("cbsa", (FX / "rdc_metro.csv").read_bytes(), "csv"))
    v = p.obs.set_index(["metric_id", "geo_id", "period"])["value"]
    assert ("rdc_active_listings", "cbsa:12420", date(2026, 10, 1)) in v.index
    cut = v[("rdc_price_cut_share", "cbsa:35620", date(2026, 10, 1))]
    assert 1 < cut < 60     # stored as a percent
    assert set(p.obs["metric_id"]) == {"rdc_active_listings", "rdc_new_listings", "rdc_days_on_market", "rdc_price_cut_share"}


def test_indeed_weekly():
    ld = IndeedLoader(registry.load().metrics_for("indeed"))
    p = ld.parse(RawFile("cbsa", (FX / "indeed_metro.csv").read_bytes(), "csv"))
    assert set(p.obs["geo_id"]) == {"cbsa:12420"}
    assert all(d.weekday() == 4 for d in p.obs["period"])   # weeks end Friday
    s = ld.parse(RawFile("state", (FX / "indeed_state.csv").read_bytes(), "csv"))
    assert set(s.obs["geo_id"]) == {"state:48"}


def test_ces_ids_and_parse():
    assert sid("48", "12420") == "SMS48124200000000001"
    assert sid_to_geo("SMS48124200000000001") == "cbsa:12420"
    assert sid_to_geo("SMS48000000000000001") == "state:48"
    assert sid_to_geo("CES0000000001") == "nation:US"
    payload = {"status": "REQUEST_SUCCEEDED", "Results": {"series": [
        {"seriesID": "SMS48124200000000001", "data": [{"year": "2026", "period": "M10", "value": "1,412.3".replace(",", "")},
                                                     {"year": "2026", "period": "M13", "value": "1"}]},
        {"seriesID": "SMS36356200000000001", "data": [{"year": "2026", "period": "M10", "value": "10000.0"}]},
        {"seriesID": "SMS34356200000000001", "data": [{"year": "2026", "period": "M10", "value": "10000.0"}]},
    ]}}
    ld = BlsCesLoader(registry.load().metrics_for("bls_ces"))
    p = ld.parse(RawFile("x", json.dumps(payload).encode(), "json"))
    v = p.obs.set_index(["geo_id"])["value"]
    assert v["cbsa:12420"] == 1_412_300 and len(p.obs) == 2
