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


def _migration(pop, moved):
    """20 states with net migration of 100, revised by `moved` people; population `pop`."""
    ids = [f"state:{i:02d}" for i in range(1, 21)]
    old = obs([("mig", g, 100.0) for g in ids] + [("pop", g, pop) for g in ids])
    new = obs([("mig", g, 100.0 + moved) for g in ids] + [("pop", g, pop) for g in ids])
    return new, old[["metric_id", "geo_id", "period", "value"]]


def test_migration_revisions_are_judged_against_population():
    new, old = _migration(pop=1_000_000.0, moved=80)      # 80% of the migration value, 0.008% of the population
    assert not run_checks(new, Expectations(), old)["ok"]
    exp = Expectations(revision_base={"mig": "pop"})
    assert run_checks(new, exp, old)["ok"]
    # a change that is large next to the population is still held
    new, old = _migration(pop=1_000_000.0, moved=50_000)
    c = run_checks(new, exp, old)
    assert not c["ok"] and "of the base for mig" in c["hard"][0]
    # no population in the file: fall back to the plain percentage test
    new, old = _migration(pop=1_000_000.0, moved=80)
    assert not run_checks(new[new["metric_id"] == "mig"], exp, old)["ok"]


def test_population_revisions_are_still_held():
    new, old = _migration(pop=1_000_000.0, moved=0)
    new.loc[new["metric_id"] == "pop", "value"] *= 1.5
    assert not run_checks(new, Expectations(revision_base={"mig": "pop"}), old)["ok"]
