import json
from datetime import date

from pipeline import registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.bls_laus import BlsLausLoader
from pipeline.loaders.bls_qcew import BlsQcewLoader, all_quarters, area_to_geo

HEAD = ("area_fips,own_code,industry_code,agglvl_code,size_code,year,qtr,disclosure_code,qtrly_estabs,"
        "month1_emplvl,month2_emplvl,month3_emplvl,total_qtrly_wages,taxable_qtrly_wages,qtrly_contributions,avg_wkly_wage")


def test_area_mapping():
    assert area_to_geo("C3562", "cbsa") == "cbsa:35620"
    assert area_to_geo("36061", "county") == "county:36061"
    assert area_to_geo("36999", "county") is None     # 'unknown county' bucket
    assert area_to_geo("36000", "state") == "state:36"


def test_qcew_parse():
    rows = [
        "US000,0,10,10,0,2025,2,,1,100,110,120,0,0,0,1500",
        "36000,0,10,50,0,2025,2,,1,10,10,10,0,0,0,1700",
        "36061,0,10,70,0,2025,2,,1,5,5,8,0,0,0,2900",
        "36061,5,10,71,0,2025,2,,1,4,4,4,0,0,0,3000",   # private only: ignored
        "C3562,0,10,40,0,2025,2,N,1,0,0,0,0,0,0,0",       # suppressed
    ]
    reg = registry.load()
    ld = BlsQcewLoader(reg.metrics_for("bls_qcew"))
    p = ld.parse(RawFile("2025q2", ("\n".join([HEAD] + rows) + "\n").encode(), "csv"))
    v = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("qcew_employment", "county:36061")] == 6
    assert v[("qcew_avg_weekly_wage", "state:36")] == 1700
    assert v.isna()[("qcew_employment", "cbsa:35620")]
    assert set(p.obs["period"]) == {date(2025, 4, 1)}


def test_quarters_stop_before_today():
    qs = all_quarters(date(2026, 5, 2))
    assert qs[0] == (2014, 1) and qs[-1] == (2026, 2)


def test_laus_parse():
    payload = {"status": "REQUEST_SUCCEEDED", "Results": {"series": [
        {"seriesID": "LAUCN360610000000003", "data": [
            {"year": "2025", "period": "M09", "value": "4.6"},
            {"year": "2024", "period": "M13", "value": "4.4"},
            {"year": "2025", "period": "M10", "value": "-"}]},
        {"seriesID": "LAUST360000000000003", "data": [{"year": "2025", "period": "M09", "value": "4.1"}]}]}}
    reg = registry.load()
    p = BlsLausLoader(reg.metrics_for("bls_laus")).parse(RawFile("batch-000", json.dumps(payload).encode(), "json"))
    assert sorted(zip(p.obs["geo_id"], p.obs["value"])) == [("county:36061", 4.6), ("state:36", 4.1)]
    assert set(p.obs["period"]) == {date(2025, 9, 1)}


class _Resp:
    def __init__(self, payload):
        self._p = payload
        self.content = json.dumps(payload).encode()

    def raise_for_status(self):
        pass

    def json(self):
        return self._p


class _Http:
    """Fake BLS API: returns the newest month for every series, or a quota message."""
    def __init__(self, newest="M09", quota=False):
        self.calls, self.newest, self.quota, self.headers = 0, newest, quota, {}

    def post(self, url, json=None, timeout=None):
        self.calls += 1
        if self.quota:
            return _Resp({"status": "REQUEST_NOT_PROCESSED", "message": ["daily threshold ... has been reached."]})
        return _Resp({"status": "REQUEST_SUCCEEDED", "Results": {"series": [
            {"seriesID": s, "data": [{"year": "2026", "period": self.newest, "value": "4.1"}]} for s in json["seriesid"]]}})


class _Ctx:
    def __init__(self, have):
        self.have = have

    def existing_periods(self, ids):
        return self.have

    def geo_codes(self, level):
        return ["06037", "36061"]


def test_laus_skips_when_nothing_new_and_on_quota():
    reg = registry.load()
    ms = reg.metrics_for("bls_laus")
    http = _Http()
    have = {date(2026, m, 1) for m in range(1, 10)} | {date(2025, m, 1) for m in range(1, 13)} | {date(2024, 12, 1), date(2024, 11, 1), date(2024, 10, 1)}
    assert BlsLausLoader(ms, "k", http, _Ctx(have)).fetch() == []
    assert http.calls == 1                                   # only the probe
    http = _Http(newest="M10")
    files = BlsLausLoader(ms, "k", http, _Ctx(have)).fetch()
    assert len(files) == 2 and http.calls == 3               # probe + 2 batches of 50 (52 states + 2 counties)
    assert BlsLausLoader(ms, "k", _Http(quota=True), _Ctx(have)).fetch() == []
