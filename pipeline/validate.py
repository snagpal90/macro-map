"""Checks a parsed release before it can reach the map. A failed hard check holds the release."""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd


@dataclass
class Expectations:
    min_rows: int = 1
    # minimum number of distinct places per level, e.g. {"state": 51, "county": 3100}
    min_places: dict[str, int] = field(default_factory=dict)
    max_null_share: float = 0.02
    # a revision to an existing value larger than this share is "big"
    revision_tolerance: float = 0.10
    # hold the release if more than this share of overlapping values got a big revision
    max_big_revision_share: float = 0.05
    # metrics with small or near-zero values (net migration, births in small counties), where a minor revision is a
    # huge percentage: judge the change as a share of another metric for the same place and period,
    # e.g. {"pop_net_intl_mig": "pop_total"}
    revision_base: dict[str, str] = field(default_factory=dict)
    base_tolerance: float = 0.005   # "big" for those metrics: a change over 0.5% of the base
    # place-count drop vs the metric's latest loaded period, per level: warn above warn share, hold above max
    warn_place_drop: float = 0.05
    max_place_drop: float = 0.50
    # counties vs their state, for additive metrics: tolerance, and the share of states over it that holds a release
    reconcile_tolerance: float = 0.01
    max_over_share: float = 0.25
    hold_over_gap: float = 0.05     # ...and only when the median state is this far over (gross double counting)


# Units whose county values add up to the state value. A metric can opt in or out with config `reconcile: true/false`.
ADDITIVE_UNITS = {"count", "people", "jobs", "units", "mw", "tons"}


def reconcile(obs: pd.DataFrame, additive: set[str], exp: Expectations) -> tuple[list, list, dict]:
    """County totals vs the state value published in the same release, per metric and period.
    Counties summing to less than the state is common and fine (suppressed cells, 'county unknown' records), so
    it only warns. Counties summing to more than the state points to double counting or a unit mix-up: hold the
    release when that happens in more than max_over_share of states and the median state is hold_over_gap over;
    smaller gaps (survey vs administrative totals) only warn."""
    hard, warn, stats = [], [], {}
    x = obs[obs["metric_id"].isin(additive) & obs["value"].notna()]
    if x.empty:
        return hard, warn, stats
    lv = x["geo_id"].str.split(":").str[0]
    st = x[lv == "state"].assign(state=lambda d: d["geo_id"].str.split(":").str[1])
    co = x[lv == "county"].assign(state=lambda d: d["geo_id"].str.split(":").str[1].str[:2])
    if st.empty or co.empty:
        return hard, warn, stats
    sums = co.groupby(["metric_id", "period", "state"])["value"].agg(["sum", "count"]).reset_index()
    m = sums.merge(st[["metric_id", "period", "state", "value"]], on=["metric_id", "period", "state"])
    m = m[m["value"].abs() > 0]
    if m.empty:
        return hard, warn, stats
    m["gap"] = m["sum"] / m["value"] - 1
    for mid, g in m.groupby("metric_id"):
        latest = g[g["period"] == g["period"].max()]
        over = latest[latest["gap"] > exp.reconcile_tolerance]
        under = latest[latest["gap"] < -exp.reconcile_tolerance]
        stats[mid] = {"states": int(len(latest)), "over": int(len(over)), "under": int(len(under)),
                      "median_gap": round(float(latest["gap"].median()), 4)}
        if (len(latest) >= 5 and len(over) / len(latest) > exp.max_over_share
                and latest["gap"].median() > exp.hold_over_gap):
            hard.append(f"{mid}: counties add up to more than the state in {len(over)} of {len(latest)} states "
                        f"(median gap {latest['gap'].median():+.1%})")
        elif len(over):
            warn.append(f"{mid}: counties exceed the state by >{exp.reconcile_tolerance:.0%} in "
                        f"{', '.join(sorted(over['state']))[:120]}")
        if len(under) and len(latest) >= 5 and len(under) / len(latest) > 0.5:
            warn.append(f"{mid}: counties fall short of the state by >{exp.reconcile_tolerance:.0%} in {len(under)} of {len(latest)} states")
    return hard, warn, stats


def place_drops(obs: pd.DataFrame, prev_places: dict, exp: Expectations) -> tuple[list, list]:
    """prev_places: {metric_id: {level: places in the latest loaded period}}. Compares the newest period in obs."""
    hard, warn = [], []
    if not prev_places or obs.empty:
        return hard, warn
    x = obs[obs["value"].notna()].assign(level=lambda d: d["geo_id"].str.split(":").str[0])
    for mid, g in x.groupby("metric_id"):
        latest = g[g["period"] == g["period"].max()]
        for level, n in latest.groupby("level")["geo_id"].nunique().items():
            before = (prev_places.get(mid) or {}).get(level)
            if not before or before < 20:
                continue
            drop = 1 - n / before
            if drop > exp.max_place_drop:
                hard.append(f"{mid}: {n} {level} places vs {before} last time ({drop:.0%} fewer)")
            elif drop > exp.warn_place_drop:
                warn.append(f"{mid}: {n} {level} places vs {before} last time ({drop:.0%} fewer)")
    return hard, warn


def run_checks(obs: pd.DataFrame, exp: Expectations, previous: pd.DataFrame | None = None,
               additive: set[str] | None = None, prev_places: dict | None = None) -> dict:
    """Returns {'ok': bool, 'hard': [...failures], 'warnings': [...], 'stats': {...}}."""
    hard, warn = [], []
    stats: dict = {"rows": int(len(obs))}

    if len(obs) < exp.min_rows:
        hard.append(f"only {len(obs)} rows, expected at least {exp.min_rows}")

    if len(obs):
        null_share = float(obs["value"].isna().mean())
        stats["null_share"] = round(null_share, 4)
        if null_share > exp.max_null_share:
            hard.append(f"{null_share:.1%} of values are blank (limit {exp.max_null_share:.0%})")

        level = obs["geo_id"].str.split(":").str[0]
        counts = obs.assign(level=level).groupby("level")["geo_id"].nunique().to_dict()
        stats["places_by_level"] = {k: int(v) for k, v in counts.items()}
        for lv, need in exp.min_places.items():
            if counts.get(lv, 0) < need:
                hard.append(f"{counts.get(lv, 0)} {lv} places, expected at least {need}")

        dupes = int(obs.duplicated(["metric_id", "geo_id", "period"]).sum())
        if dupes:
            hard.append(f"{dupes} duplicate metric/place/period rows")

    if previous is not None and not previous.empty and len(obs):
        m = obs.merge(previous, on=["metric_id", "geo_id", "period"], suffixes=("", "_prev"))
        m["scale"], m["limit"] = m["value_prev"].abs(), exp.revision_tolerance
        for mid, base in exp.revision_base.items():
            b = (obs[obs["metric_id"] == base].drop_duplicates(["geo_id", "period"])
                 .set_index(["geo_id", "period"])["value"])
            mine = m["metric_id"] == mid
            scale = pd.Series(b.reindex(pd.MultiIndex.from_frame(m.loc[mine, ["geo_id", "period"]])).to_numpy(),
                              index=m.index[mine], dtype=float)
            ok = scale[scale.abs() > 0].index      # no base value: keep the plain percentage test
            m.loc[ok, "scale"], m.loc[ok, "limit"] = scale[ok].abs(), exp.base_tolerance
        m = m[m["scale"] > 0]
        if len(m):
            rel = (m["value"] - m["value_prev"]).abs() / m["scale"]
            big = rel > m["limit"]
            share = float(big.mean())
            note = (f" ({exp.base_tolerance:.1%} of the base for {', '.join(sorted(exp.revision_base))})"
                    if exp.revision_base else "")
            stats["overlap_rows"] = int(len(m))
            stats["revised_rows"] = int((rel > 1e-9).sum())
            stats["big_revision_share"] = round(share, 4)
            if share > exp.max_big_revision_share:
                hard.append(f"{share:.1%} of existing values moved more than {exp.revision_tolerance:.0%}{note}")
            elif big.any():
                warn.append(f"{int(big.sum())} values revised by more than {exp.revision_tolerance:.0%}{note}")

    if additive and len(obs):
        h, w, rs = reconcile(obs, additive, exp)
        hard += h
        warn += w
        if rs:
            stats["reconcile"] = rs
    if prev_places and len(obs):
        h, w = place_drops(obs, prev_places, exp)
        hard += h
        warn += w

    return {"ok": not hard, "hard": hard, "warnings": warn, "stats": stats}
