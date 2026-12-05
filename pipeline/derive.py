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
    for m in reg.metrics.values():
        targets = (m.config or {}).get("aggregate_to") or []
        if m.status != "live" or not targets:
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
    with conn.cursor() as cur:
        cur.execute("select core.refresh_coverage()")
        out["_coverage_rows"] = cur.fetchone()[0]
    conn.commit()
    return out
