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


def test_iso_queues_parse():
    import gzip

    import pandas as pd

    from pipeline.loaders.iso_queues import IsoQueuesLoader
    df = pd.DataFrame([
        {"iso": "Ercot", "Queue ID": "A", "County": "Travis", "State": "TX", "Generation Type": "Gas",
         "Capacity (MW)": "300", "Queue Date": "2026-03-01", "Status": "Active"},
        {"iso": "Ercot", "Queue ID": "B", "County": "Travis, Hays", "State": "Texas", "Generation Type": "Battery Storage",
         "Capacity (MW)": "200", "Queue Date": "2024-06-01", "Status": "Active"},
        {"iso": "MISO", "Queue ID": "C", "County": "Cook", "State": "IL", "Generation Type": "Solar",
         "Capacity (MW)": "100", "Queue Date": "2025-12-15", "Status": "Withdrawn"},
    ])
    lookup = {("48", "travis"): "county:48453", ("48", "hays"): "county:48209", ("17", "cook"): "county:17031"}
    ld = IsoQueuesLoader(registry.load().metrics_for("iso_queues"))
    p = ld.parse(RawFile("2026-11", gzip.compress(df.to_csv(index=False).encode()), "csv.gz"), lookup=lookup)
    v = p.obs.set_index(["metric_id", "geo_id", "period"])["value"]
    nov = date(2026, 11, 1)
    assert v[("isoq_active_mw", "county:48453", nov)] == 400      # 300 + half of 200
    assert v[("isoq_active_gas_mw", "county:48453", nov)] == 300
    assert v[("isoq_active_storage_mw", "county:48209", nov)] == 100
    assert ("isoq_active_mw", "county:17031", nov) not in v.index  # withdrawn
    assert v[("isoq_new_mw_12m", "county:48453", nov)] == 300      # B was filed more than 12 months ago
    assert v[("isoq_new_mw_12m", "county:17031", nov)] == 100      # filed, then withdrawn, still a new request
    assert p.notes["placed_in_county_share"] == 1.0


def test_iso_queues_reads_a_month_again_until_every_operator_answers(conn, monkeypatch):
    import sys
    import types

    import pandas as pd

    from pipeline import db
    from pipeline.loaders import iso_queues as Q
    from pipeline.loaders.base import Context
    monkeypatch.delenv("PJM_API_KEY", raising=False)
    down = {"NYISO"}

    def operator(name):
        class Operator:
            def get_interconnection_queue(self):
                if name in down:
                    raise RuntimeError("202")
                return pd.DataFrame([{"Queue ID": name, "County": "Travis", "State": "TX", "Generation Type": "Gas",
                                      "Capacity (MW)": 300, "Queue Date": "2026-03-01", "Status": "Active"}])
        return Operator
    monkeypatch.setitem(sys.modules, "gridstatus", types.SimpleNamespace(**{n: operator(n) for n in Q.ISOS}))
    month = date.today().replace(day=1)
    ctx = Context(conn)
    ld = Q.IsoQueuesLoader(registry.load().metrics_for("iso_queues"), context=ctx)
    monkeypatch.setattr(ctx, "existing_periods", lambda ids: {month})

    def loaded(operators):
        db.record_release(conn, source_id="iso_queues", dataset=f"{month:%Y-%m}", digest=str(operators), file_key="", row_count=1,
                          status="loaded", checks={"ok": True, **({"notes": {"operators": operators}} if operators else {})})

    others = sorted(set(Q.ISOS) - {"PJM", "NYISO"})
    loaded(None)                                    # loaded before operators were recorded
    assert ld.fetch() == []                         # New York still down: keep what we have
    loaded(others)
    assert ld.fetch() == []
    down.clear()
    down.add("MISO")
    assert ld.fetch() == []                         # gaining New York by losing MISO isn't better
    down.clear()
    raw = ld.fetch()
    assert len(raw) == 1 and ld.parse(raw[0], lookup={}).notes["operators"] == sorted(others + ["NYISO"])
    loaded(sorted(others + ["NYISO"]))
    monkeypatch.setitem(sys.modules, "gridstatus", None)
    assert ld.fetch() == []                         # complete: nothing is downloaded
