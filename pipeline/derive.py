"""Derived values: metro and state totals built from counties, for additive metrics a source doesn't publish
at that level (e.g. BEA metro GDP, permits). Uses the current county-to-metro membership.

A metro value is written only when every member county has a value for that period, so a missing county
never makes a metro look smaller than it is.
"""
from __future__ import annotations

import hashlib

import pandas as pd

from . import db, registry

AGG_SQL = {
    "cbsa": """
        with members as (
            select from_geo, to_geo, count(*) over (partition by to_geo) as n_members
            from core.geo_crosswalk where method = 'membership'
        ),
        vals as (
            select g.geo_id, v.period, v.value
            from core.latest_values(%(m)s) v join core.geography g using (geo_key)
            where g.level = 'county'
        )
        select m.to_geo as geo_id, v.period, sum(v.value) as value, count(v.value) as have, max(m.n_members) as need
        from members m join vals v on v.geo_id = m.from_geo
        group by m.to_geo, v.period""",
    "state": """
        select 'state:' || g.state_fips as geo_id, v.period, sum(v.value) as value,
               count(v.value) as have, count(*) as need
        from core.latest_values(%(m)s) v join core.geography g using (geo_key)
        where g.level = 'county' and g.state_fips is not null
        group by 1, 2""",
    "nation": """
        select 'nation:US' as geo_id, v.period, sum(v.value) as value, count(v.value) as have, count(*) as need
        from core.latest_values(%(m)s) v join core.geography g using (geo_key)
        where g.level = 'county'
        group by 2""",
}


def run(conn) -> dict:
    reg = registry.load()
    out = {}
    with conn.cursor() as cur:
        cur.execute("select core.ensure_membership()")
        out["_membership_rows"] = cur.fetchone()[0]
    conn.commit()
    with conn.cursor() as cur:
        cur.execute("select core.changed_sources()")
        changed = set(cur.fetchone()[0] or [])
    for m in reg.metrics.values():
        targets = (m.config or {}).get("aggregate_to") or []
        if m.status != "live" or not targets:
            continue
        if m.source not in changed:   # nothing new from this source since the last run: totals can't have changed
            out[m.metric_id] = "unchanged"
            continue
        frames = []
        for level in targets:
            with conn.cursor() as cur:
                cur.execute(AGG_SQL[level], {"m": m.metric_id})
                rows = cur.fetchall()
            df = pd.DataFrame(rows, columns=["geo_id", "period", "value", "have", "need"])
            if (m.config or {}).get("aggregate_missing", "skip") == "skip":
                df = df[df["have"] == df["need"]]   # strict: every member county must report
            frames.append(df[["geo_id", "period", "value"]])
        obs = pd.concat(frames, ignore_index=True).assign(metric_id=m.metric_id, moe=None)
        if obs.empty:
            continue
        digest = hashlib.sha256(pd.util.hash_pandas_object(obs.sort_values(["geo_id", "period"]),
                                                            index=False).values.tobytes()).hexdigest()
        if db.release_seen(conn, m.source, f"derived-{m.metric_id}", digest):
            out[m.metric_id] = "unchanged"
            continue
        rid = db.record_release(conn, source_id=m.source, dataset=f"derived-{m.metric_id}", digest=digest,
                                file_key=None, row_count=len(obs), status="loaded",
                                checks={"derived_from": "county", "levels": targets})
        out[m.metric_id] = db.load_observations(conn, rid, obs)
        conn.commit()
    out.update(compute(conn, reg))
    from . import scorecard
    out["_scorecard"] = scorecard.run(conn, changed)
    from . import market_cycle
    out["_market_cycle"] = market_cycle.run(conn)
    with conn.cursor() as cur:
        cur.execute("select core.refresh_coverage()")
        out["_coverage_layers_refreshed"] = cur.fetchone()[0]
    conn.commit()
    return out


# ---------------------------------------------------------------- computed ratios
LEVELS = ("state", "cbsa", "county")


def series(conn, metric_id: str) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute("""select g.geo_id, v.period, v.value from core.latest_values(%s) v
                       join core.geography g using (geo_key) where g.level = any(%s) and v.value is not null""",
                    (metric_id, list(LEVELS)))
        df = pd.DataFrame(cur.fetchall(), columns=["geo_id", "period", "value"])
    df["year"] = pd.to_datetime(df["period"]).dt.year
    return df


def by_year(df: pd.DataFrame, need: int = 1) -> pd.DataFrame:
    """One value per place and year (mean of sub-annual values; needs `need` values in the year)."""
    g = df.groupby(["geo_id", "year"])["value"].agg(["mean", "count"])
    return g[g["count"] >= need]["mean"].unstack("year")


def permits_5y(conn) -> pd.DataFrame:
    p = by_year(series(conn, "permits_units"))
    return p.T.rolling(5, min_periods=5).sum().T   # years Y-4..Y


def per_permit(change: pd.DataFrame, permits: pd.DataFrame) -> pd.DataFrame:
    years = [y for y in change.columns if y in permits.columns]
    c, p = change[years].align(permits[years], join="inner")
    return (c / p.where(p >= 50)).round(2)


def residents_per_permit_5y(conn) -> pd.DataFrame:
    pop = by_year(series(conn, "pop_total"))
    return per_permit(pop - pop.shift(5, axis=1), permits_5y(conn))


def jobs_per_permit_5y(conn) -> pd.DataFrame:
    jobs = by_year(series(conn, "qcew_employment"), need=4)
    return per_permit(jobs - jobs.shift(5, axis=1), permits_5y(conn))


def ratio(conn, num: str, den: str, scale: float = 1.0, digits: int = 2, num_need: int = 1) -> pd.DataFrame:
    a, b = by_year(series(conn, num), need=num_need), by_year(series(conn, den))
    a, b = a.align(b, join="inner")
    return (scale * a / b).round(digits)


COMPUTE = {
    "residents_per_permit_5y": residents_per_permit_5y,
    "jobs_per_permit_5y": jobs_per_permit_5y,
    "rent_to_income_pct": lambda c: ratio(c, "acs_median_gross_rent", "acs_median_hh_income", 1200, 1),
    "value_to_income": lambda c: ratio(c, "acs_median_home_value", "acs_median_hh_income", 1, 2),
    "zhvi_to_income": lambda c: ratio(c, "zhvi", "acs_median_hh_income", 1, 2, num_need=6),
    "nh_occupancy_pct": lambda c: ratio(c, "nh_residents", "nh_beds", 100, 1),
}


def compute(conn, reg) -> dict:
    out = {}
    for m in reg.metrics.values():
        fn = COMPUTE.get((m.config or {}).get("compute", ""))
        if m.status != "live" or fn is None:
            continue
        wide = fn(conn)
        if wide is None or wide.empty:
            continue
        long = wide.stack().rename("value").reset_index()
        long.columns = ["geo_id", "year", "value"]
        long = long[long["value"].notna() & long["value"].map(lambda v: abs(v) != float("inf"))]
        long = long[long["geo_id"].str.split(":").str[0].isin(m.levels)]
        if long.empty:
            continue
        obs = pd.DataFrame({"metric_id": m.metric_id, "geo_id": long["geo_id"],
                            "period": long["year"].map(lambda y: pd.Timestamp(int(y), 1, 1).date()),
                            "value": long["value"].astype(float), "moe": None})
        digest = hashlib.sha256(pd.util.hash_pandas_object(obs.sort_values(["geo_id", "period"]),
                                                            index=False).values.tobytes()).hexdigest()
        if db.release_seen(conn, m.source, f"computed-{m.metric_id}", digest):
            out[m.metric_id] = "unchanged"
            continue
        rid = db.record_release(conn, source_id=m.source, dataset=f"computed-{m.metric_id}", digest=digest,
                                file_key=None, row_count=len(obs), status="loaded",
                                checks={"computed": (m.config or {}).get("compute")})
        out[m.metric_id] = db.load_observations(conn, rid, obs)
        conn.commit()
    return out
