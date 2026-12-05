from datetime import date

from pipeline import registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.census_pep import CensusPepLoader
from pipeline.loaders.fred import FredLoader
from pipeline.validate import run_checks

from .helpers import fred_json, pep_state_csv


def test_fred_parse_skips_missing_values():
    reg = registry.load()
    ld = FredLoader(reg.metrics_for("fred"))
    raw = RawFile("DGS10", fred_json([("2025-01-02", "4.57"), ("2025-01-03", "."), ("2025-01-06", "4.62")]), "json")
    p = ld.parse(raw)
    assert list(p.obs["value"]) == [4.57, 4.62]
    assert set(p.obs["metric_id"]) == {"treasury_10y"}
    assert p.obs["period"].iloc[0] == date(2025, 1, 2)


def test_pep_state_parse_periods_and_levels():
    reg = registry.load()
    ld = CensusPepLoader(reg.metrics_for("census_pep"))
    csv = pep_state_csv({"US": {2020: 331_000_000, 2021: 332_000_000},
                         "06": {2020: 39_500_000, 2021: 39_200_000}})
    p = ld.parse(RawFile("state-v2021", csv, "csv"))
    obs = p.obs.set_index(["metric_id", "geo_id", "period"])["value"]
    assert obs[("pop_total", "state:06", date(2021, 7, 1))] == 39_200_000
    # flows: 2020 skipped (partial year); 2021 stored at period start, July 1 2020
    assert ("pop_births", "state:06", date(2020, 7, 1)) in obs.index
    assert not any(k[0] == "pop_births" and k[2] == date(2019, 7, 1) for k in obs.index)
    # domestic migration is not declared at nation level, so the US row is dropped
    assert ("pop_net_domestic_mig", "nation:US", date(2020, 7, 1)) not in obs.index
    assert set(p.geos["geo_id"]) == {"nation:US", "state:06"}


def test_checks_hold_on_missing_places():
    reg = registry.load()
    ld = CensusPepLoader(reg.metrics_for("census_pep"))
    p = ld.parse(RawFile("state-v2021", pep_state_csv({"US": {2021: 1}, "06": {2021: 2}}), "csv"))
    res = run_checks(p.obs, p.expectations)
    assert not res["ok"] and any("state places" in h for h in res["hard"])


def test_pep_history_keeps_only_2010s():
    reg = registry.load()
    ld = CensusPepLoader(reg.metrics_for("census_pep"))
    years = {y: 100 + y for y in range(2010, 2021)}
    csv = pep_state_csv({"US": years, "06": years})
    p = ld.parse(RawFile("state-v2020h", csv, "csv"))
    pop = p.obs[p.obs.metric_id == "pop_total"]
    assert pop["period"].max() == date(2019, 7, 1) and pop["period"].min() == date(2010, 7, 1)
    births = p.obs[p.obs.metric_id == "pop_births"]
    assert births["period"].min() == date(2010, 7, 1)   # BIRTHS2011: July 2010 - June 2011
    assert births["period"].max() == date(2019, 7, 1)   # BIRTHS2020: July 2019 - June 2020
