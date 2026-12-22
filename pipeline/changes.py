"""What's new: what each feed update changed, for the app's Data > What's new page.

The value store keeps every past value with the release it came from, and a release only adds rows where a value is
new or different. So comparing the values as they stood before a day's releases with the values after them gives, per
layer and geography level:

  new periods   periods that level did not have before
  revisions     values already published that the source has since changed
  swings        places whose growth changed most between the previous reading and the new one

How a swing is measured (METHOD in the stored detail):
  swing    change from a year earlier at the new reading, minus the same figure at the previous reading. Comparing with
           a year earlier keeps seasonal ups and downs out. Percent for amounts, points for rates.
  change   the new reading minus the previous one, used when the layer has no year-earlier figures yet
  flow     for flows such as net migration: people (or dollars) per 1,000 residents, new period minus previous

Places need FLOOR residents to be listed (the scorecard's floor), except states. Percent changes on counts need a
starting value of MIN_BASE, so 2 permits becoming 20 doesn't top the list.

All releases loaded on one New York day count as one update. Results go to core.data_change; days are worked out newest
first and saved one by one, so a long first run can stop at the time budget and carry on the next night.
"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta

import numpy as np
import pandas as pd

FLOOR = 250_000
MIN_BASE = 50
COUNT_UNITS = {"people", "units", "count", "jobs"}
TOP = 8
LEVELS = ["nation", "state", "cbsa", "county"]     # tracts are counted but not listed
BACKFILL_DAYS = 60
BUDGET_SECONDS = 300
DAY = "(r.fetched_at at time zone 'America/New_York')::date"


def year_before(p: date, periods: list[date]) -> date | None:
    """The period a year before p: the same date if loaded, else the nearest within a week (weekly and daily data)."""
    try:
        target = p.replace(year=p.year - 1)
    except ValueError:                              # Feb 29
        target = p.replace(year=p.year - 1, day=28)
    if target in periods:
        return target
    near = [q for q in periods if abs((q - target).days) <= 7]
    return min(near, key=lambda q: abs((q - target).days)) if near else None


def delta(new: pd.Series, old: pd.Series, growth: str, unit: str) -> pd.Series:
    """Percent change for amounts, plain difference for rates and flows."""
    if growth != "pct":
        return new - old
    base = MIN_BASE if unit in COUNT_UNITS else 0
    return 100 * (new / old.where((old > 0) & (old >= base)) - 1)


def swings(w: pd.DataFrame, now: date, prev: date, now_yr: date | None, prev_yr: date | None,
           growth: str, unit: str, pop: pd.Series) -> tuple[str, pd.DataFrame]:
    """w: one row per place, one column per period. Returns the method and value, prev, chg, prev_chg, swing per place."""
    col = lambda p: w[p] if p is not None and p in w.columns else pd.Series(np.nan, index=w.index)
    out = pd.DataFrame({"value": col(now), "prev": col(prev)})
    if growth == "none":
        per = 1000 / pop.reindex(w.index)
        out["chg"], out["prev_chg"] = out["value"] * per, out["prev"] * per
        method = "flow"
    else:
        out["chg"], out["prev_chg"] = delta(col(now), col(now_yr), growth, unit), delta(col(prev), col(prev_yr), growth, unit)
        method = "swing"
    out["swing"] = out["chg"] - out["prev_chg"]
    if method == "swing" and out["swing"].notna().sum() == 0:
        out["chg"], out["prev_chg"] = delta(out["value"], out["prev"], growth, unit), np.nan
        out["swing"] = out["chg"]
        method = "change"
    return method, out.replace([np.inf, -np.inf], np.nan)


def _num(v):
    return None if v is None or pd.isna(v) else float(f"{float(v):.8g}")


def _records(df: pd.DataFrame, names: dict[int, tuple[str, str]], cols: list[str]) -> list[dict]:
    return [{"geo_id": names[k][0], "name": names[k][1], **{c: _num(r[c]) for c in cols}} for k, r in df.iterrows()]


def revisions(rows: pd.DataFrame, growth: str, unit: str, pop: pd.Series, eligible: set[int]) -> tuple[pd.DataFrame, float | None]:
    """Revised values with their change (same measure as delta; per 1,000 residents for flows) and the typical size."""
    r = rows.dropna(subset=["now", "prev"]).copy()
    r["chg"] = delta(r["now"], r["prev"], growth, unit)
    if growth == "none":
        r["chg"] = r["chg"] * 1000 / r["geo_key"].map(pop)
    r = r[r["geo_key"].isin(eligible)].replace([np.inf, -np.inf], np.nan).dropna(subset=["chg"])
    typical = float(r["chg"].abs().median()) if len(r) else None
    # one line per place: its largest revision
    r = r.assign(size=r["chg"].abs()).sort_values(["size", "period"], ascending=False).drop_duplicates("geo_key")
    return r.head(TOP), typical


def _first_load(conn, key: int, rel: list[int], known: list[str]) -> list[dict]:
    """Levels with nothing before this day: counts only (a first load can be a million values)."""
    with conn.cursor() as cur:
        cur.execute("""select g.level, min(o.period), max(o.period), count(distinct o.period), count(*), count(distinct o.geo_key)
                       from core.observation o join core.geography g using (geo_key)
                       where o.metric_key = %s and o.release_id = any(%s) and o.value is not null and g.level <> all(%s)
                       group by g.level""", (key, rel, known))
        return [{"level": level, "kind": "new_layer", "latest_period": last, "prev_period": None, "new_periods": n_periods,
                 "new_values": n, "revised_values": 0, "revised_places": 0,
                 "summary": {"first_period": first, "places": places}, "detail": {}}
                for level, first, last, n_periods, n, places in cur.fetchall()]


def _touched(conn, key: int, rel: list[int], known: list[str]) -> pd.DataFrame:
    """Values the day's releases wrote for one layer, each with the value that stood before (had = there was one)."""
    with conn.cursor() as cur:
        cur.execute("""
            select g.level, o.geo_key, o.period,
                   (array_agg(o.value order by o.release_id desc) filter (where o.release_id >= %(first)s))[1],
                   (array_agg(o.value order by o.release_id desc) filter (where o.release_id < %(first)s))[1],
                   bool_or(o.release_id < %(first)s)
            from core.observation o join core.release r using (release_id) join core.geography g using (geo_key)
            where o.metric_key = %(k)s and r.status = 'loaded' and o.release_id <= %(last)s and g.level = any(%(known)s)
            group by g.level, o.geo_key, o.period
            having bool_or(o.release_id = any(%(rel)s))""", {"k": key, "first": min(rel), "last": max(rel), "rel": rel, "known": known})
        return pd.DataFrame(cur.fetchall(), columns=["level", "geo_key", "period", "now", "prev", "had"])


def _before(conn, key: int, first: int) -> dict[str, set[date]]:
    """Periods each level had before the day's first release."""
    with conn.cursor() as cur:
        cur.execute("""select distinct g.level, o.period from core.observation o
                       join core.release r using (release_id) join core.geography g using (geo_key)
                       where o.metric_key = %s and r.status = 'loaded' and o.release_id < %s and o.value is not null""",
                    (key, first))
        out: dict[str, set[date]] = {}
        for level, p in cur.fetchall():
            out.setdefault(level, set()).add(p)
        return out


def _values(conn, key: int, level: str, periods: list[date], last: int) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute("""select distinct on (o.geo_key, o.period) o.geo_key, o.period, o.value
                       from core.observation o join core.release r using (release_id) join core.geography g using (geo_key)
                       where o.metric_key = %s and g.level = %s and o.period = any(%s) and r.status = 'loaded' and o.release_id <= %s
                       order by o.geo_key, o.period, o.release_id desc""", (key, level, periods, last))
        df = pd.DataFrame(cur.fetchall(), columns=["geo_key", "period", "value"])
    return df.assign(value=df["value"].astype(float)).pivot(index="geo_key", columns="period", values="value")


def layer_changes(conn, m: dict, rel: list[int], names: dict, levels_of: dict, pop: pd.Series) -> list[dict]:
    """One row per geography level that a day's releases changed for one layer."""
    before = _before(conn, m["key"], min(rel))
    out = _first_load(conn, m["key"], rel, list(before))
    touched = _touched(conn, m["key"], rel, list(before)) if before else pd.DataFrame()
    if touched.empty:
        return out
    touched[["now", "prev"]] = touched[["now", "prev"]].astype(float)
    for level, t in touched.groupby("level"):
        had = before[level]
        added = t[~t["had"].astype(bool) & t["now"].notna()]
        same = np.isclose(t["now"], t["prev"], rtol=1e-6, atol=0, equal_nan=True)
        rev = t[t["had"].astype(bool) & ~same]              # a margin-of-error-only change is not a revision
        if added.empty and rev.empty:
            continue
        fresh = set(added["period"]) - had
        periods = sorted(had | fresh)
        latest, prev = periods[-1], max(had)
        kind = "new_period" if latest > prev else "revised" if len(rev) else "filled"
        row = {"level": level, "kind": kind, "latest_period": latest, "prev_period": prev, "new_periods": len(fresh),
               "new_values": len(added), "revised_values": len(rev), "revised_places": int(rev["geo_key"].nunique()),
               "summary": {}, "detail": {}}
        out.append(row)
        if level not in LEVELS:
            continue
        eligible = {k for k in levels_of.get(level, ()) if level in ("nation", "state") or pop.get(k, 0) >= FLOOR}
        if len(rev):
            top, typical = revisions(rev, m["growth"], m["unit"], pop, eligible)
            row["summary"]["typical_revision"] = _num(typical)
            row["detail"]["revisions"] = [
                {"geo_id": names[r.geo_key][0], "name": names[r.geo_key][1], "period": r.period, "old": _num(r.prev),
                 "new": _num(r.now), "chg": _num(r.chg)} for r in top.itertuples()]
        if kind != "new_period":
            continue
        now_yr, prev_yr = year_before(latest, periods), year_before(prev, periods)
        w = _values(conn, m["key"], level, sorted({p for p in (latest, prev, now_yr, prev_yr) if p}), max(rel))
        method, s = swings(w, latest, prev, now_yr, prev_yr, m["growth"], m["unit"], pop)
        cols = ["value", "prev", "chg", "prev_chg", "swing"]
        s = s[s.index.isin(eligible)]
        if level == "nation":
            s = s.dropna(subset=["value"])
            if len(s):
                row["summary"]["us"] = {c: _num(s.iloc[0][c]) for c in cols}
            row["summary"]["method"] = method
            continue
        s = s.dropna(subset=["swing"]).sort_values("swing", ascending=False)
        up, down = _records(s[s["swing"] > 0].head(TOP), names, cols), _records(s[s["swing"] < 0].tail(TOP)[::-1], names, cols)
        row["summary"].update(method=method, compared=len(s), up=up[0] if up else None, down=down[0] if down else None)
        row["detail"].update(method=method, up=up, down=down)
    return out


def pending_days(conn) -> list[tuple]:
    """Days whose loaded releases haven't been worked out yet (or grew since), newest first."""
    with conn.cursor() as cur:
        cur.execute(f"""
            select d.day, d.rel, d.updated_at from (
                select {DAY} as day, array_agg(r.release_id order by r.release_id) rel, max(r.fetched_at) updated_at
                from core.release r where r.status = 'loaded' and r.fetched_at > now() - %s * interval '1 day' group by 1) d
            left join core.data_change_day x using (day)
            where x.day is null or x.last_release_id < d.rel[array_upper(d.rel, 1)] or x.releases <> array_length(d.rel, 1)
            order by d.day desc""", (BACKFILL_DAYS,))
        return cur.fetchall()


def run(conn, budget: float = BUDGET_SECONDS) -> dict:
    t0 = time.monotonic()
    days = pending_days(conn)
    out: dict = {"days": {}, "left_for_next_run": 0}
    if days:
        with conn.cursor() as cur:
            cur.execute("select geo_key, geo_id, name, level from core.geography where level = any(%s)", (LEVELS,))
            geo = cur.fetchall()
            cur.execute("""select distinct on (geo_key) geo_key, value from core.latest_values('pop_total')
                           where value > 0 order by geo_key, period desc""")
            pop = pd.Series({k: float(v) for k, v in cur.fetchall()}, dtype=float)
            # which layers each release wrote to: one pass, limited to the sources involved
            rel_all = [r for _, rel, _ in days for r in rel]
            cur.execute("""select distinct o.release_id, m.metric_key, m.growth, m.unit
                           from core.observation o join core.metric m using (metric_key)
                           where o.release_id = any(%(r)s) and m.source_id in
                                 (select source_id from core.release where release_id = any(%(r)s))""", {"r": rel_all})
            wrote: dict[int, list] = {}
            for rid, key, growth, unit in cur.fetchall():
                wrote.setdefault(rid, []).append({"key": key, "growth": growth, "unit": unit})
        names = {k: (gid, name) for k, gid, name, _ in geo}
        levels_of: dict[str, set] = {}
        for k, _, _, level in geo:
            levels_of.setdefault(level, set()).add(k)
    for i, (day, rel, updated_at) in enumerate(days):
        if i and time.monotonic() - t0 > budget:
            out["left_for_next_run"] = len(days) - i
            break
        layers = {m["key"]: m for rid in rel for m in wrote.get(rid, [])}
        rows = [(m["key"], r) for m in layers.values() for r in layer_changes(conn, m, rel, names, levels_of, pop)]
        with conn.cursor() as cur:
            cur.execute("delete from core.data_change where day = %s", (day,))
            cur.executemany(
                """insert into core.data_change (day, metric_key, level, kind, latest_period, prev_period, new_periods,
                       new_values, revised_values, revised_places, summary, detail)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [(day, key, r["level"], r["kind"], r["latest_period"], r["prev_period"], r["new_periods"], r["new_values"],
                  r["revised_values"], r["revised_places"], json.dumps(r["summary"], default=str),
                  json.dumps(r["detail"], default=str)) for key, r in rows])
            cur.execute("""insert into core.data_change_day (day, last_release_id, updated_at, releases) values (%s, %s, %s, %s)
                           on conflict (day) do update set last_release_id = excluded.last_release_id,
                               updated_at = excluded.updated_at, releases = excluded.releases""",
                        (day, max(rel), updated_at, len(rel)))
        conn.commit()
        out["days"][str(day)] = len({key for key, _ in rows})
    with conn.cursor() as cur:
        cur.execute("update core.data_change_state set last_checked = now() where id = 1")
    conn.commit()
    out["seconds"] = round(time.monotonic() - t0, 1)
    return out
