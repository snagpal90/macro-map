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


def run_checks(obs: pd.DataFrame, exp: Expectations, previous: pd.DataFrame | None = None) -> dict:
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
        m = m[m["value_prev"].abs() > 0]
        if len(m):
            rel = (m["value"] - m["value_prev"]).abs() / m["value_prev"].abs()
            big = rel > exp.revision_tolerance
            share = float(big.mean())
            stats["overlap_rows"] = int(len(m))
            stats["revised_rows"] = int((rel > 1e-9).sum())
            stats["big_revision_share"] = round(share, 4)
            if share > exp.max_big_revision_share:
                hard.append(f"{share:.1%} of existing values moved more than {exp.revision_tolerance:.0%}")
            elif big.any():
                warn.append(f"{int(big.sum())} values revised by more than {exp.revision_tolerance:.0%}")

    return {"ok": not hard, "hard": hard, "warnings": warn, "stats": stats}
