"""County-to-state reconciliation and place-count drop checks."""
from datetime import date

import pandas as pd

from pipeline.validate import Expectations, run_checks

P = date(2025, 1, 1)


def obs(rows):
    return pd.DataFrame([{"metric_id": m, "geo_id": g, "period": P, "value": v, "moe": None} for m, g, v in rows])


def states(n, county_vals, state_val):
    """n states, each with counties county_vals and a state total state_val."""
    rows = []
    for i in range(1, n + 1):
        st = f"{i:02d}"
        rows.append(("jobs", f"state:{st}", state_val))
        rows += [("jobs", f"county:{st}{j:03d}", v) for j, v in enumerate(county_vals, 1)]
    return rows


def test_reconcile_ok_and_short():
    # counties add up exactly: no warnings; counties short (suppressed cells): warn, don't hold
    c = run_checks(obs(states(6, [40, 60], 100)), Expectations(), additive={"jobs"})
    assert c["ok"] and not c["warnings"] and c["stats"]["reconcile"]["jobs"]["median_gap"] == 0
    c = run_checks(obs(states(6, [40, 50], 100)), Expectations(), additive={"jobs"})
    assert c["ok"] and any("fall short" in w for w in c["warnings"])


def test_reconcile_double_count_holds():
    c = run_checks(obs(states(6, [100, 100], 100)), Expectations(), additive={"jobs"})
    assert not c["ok"] and "more than the state" in c["hard"][0]
    # not additive (e.g. a rate): never compared
    assert run_checks(obs(states(6, [100, 100], 100)), Expectations(), additive=set())["ok"]


def test_place_drop():
    rows = [("pop", f"county:{i:05d}", 1.0) for i in range(100)]
    assert run_checks(obs(rows), Expectations(), prev_places={"pop": {"county": 102}})["warnings"] == []
    c = run_checks(obs(rows), Expectations(), prev_places={"pop": {"county": 110}})
    assert c["ok"] and "100 county places vs 110" in c["warnings"][0]
    c = run_checks(obs(rows), Expectations(), prev_places={"pop": {"county": 250}})
    assert not c["ok"] and "60% fewer" in c["hard"][0]
    c = run_checks(obs(rows), Expectations(max_place_drop=0.7), prev_places={"pop": {"county": 250}})
    assert c["ok"]


def test_small_over_gap_only_warns():
    c = run_checks(obs(states(6, [52, 50], 100)), Expectations(), additive={"jobs"})   # 2% over everywhere
    assert c["ok"] and any("exceed the state" in w for w in c["warnings"])
