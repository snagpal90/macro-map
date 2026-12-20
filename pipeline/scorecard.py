"""Peer distributions for the place panel's scorecard.

For every layer and geography level (states, metros, counties) this stores where the peers' values fall: 101
quantiles (0th to 100th percentile) of one statistic, written to core.peer_dist. The app computes the same
statistic from a place's own series and reads its percentile off these quantiles, so a place panel needs one small
download per level and window instead of a ranking query per layer.

Peers: every state; metros and counties with 250,000+ residents (latest Census population estimate). A place below
the floor still gets a percentile against the peers.

Statistics (the app's scorecard.ts must compute them the same way):
  level   value in the layer's end period: rates, ratios, scores, distances and per-place prices (rent, wages)
  growth  over a window of N years ending at the end period: annual % rate for "pct" layers, total change for
          "diff" layers. Start = the latest period on or before end minus N years.
  per1k   flow layers (migration): value in the end period per 1,000 residents of that year
End period: the latest period where at least half as many peers report as in the layer's best-covered period, so
one early-reporting county doesn't set the date for everyone.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import registry

LEVELS = ("state", "cbsa", "county")
FLOOR = 250_000                      # residents, for metros and counties
FAST_WINDOWS = (0.25, 0.5, 1, 3, 5, 10)
ANNUAL_WINDOWS = (1, 3, 5, 10)
MIN_PEERS = 10
# "pct" layers in dollars whose level compares across places (prices, wages, per-person income), not totals
LEVEL_USD = {"qcew_avg_weekly_wage", "bea_per_capita_income", "zori", "zhvi",
             "acs_median_hh_income", "acs_median_gross_rent", "acs_median_home_value"}
QS = np.linspace(0, 1, 101)


def stats_for(m) -> list[str]:
    if m.growth == "none":
        return ["per1k"]
    if m.growth == "diff":
        return ["level", "growth"]
    return ["growth", "level"] if m.metric_id in LEVEL_USD else ["growth"]


def windows_for(m) -> tuple:
    return FAST_WINDOWS if m.frequency in ("monthly", "weekly", "daily", "quarterly") else ANNUAL_WINDOWS


def end_period(values: pd.DataFrame) -> date | None:
    n = values.groupby("period")["geo_id"].nunique()
    if n.empty:
        return None
    ok = n[n >= max(MIN_PEERS, 0.5 * n.max())]
    return ok.index.max() if len(ok) else None


def start_period(periods: list[date], end: date, years: float) -> date | None:
    cut = end - timedelta(days=round(years * 365.25)) + timedelta(days=3)   # a few days' slack for weekly data
    cand = [p for p in periods if p <= cut]
    if not cand:
        return None
    s = max(cand)
    return s if (end - s).days >= 0.75 * years * 365.25 else None


def growth_stat(s: pd.Series, e: pd.Series, start: date, end: date, kind: str) -> pd.Series:
    if kind == "diff":
        return e - s
    yrs = (end - start).days / 365.25
    ok = (s > 0) & (e > 0)
    return (100 * ((e[ok] / s[ok]) ** (1 / yrs) - 1))


def quantiles(v: pd.Series) -> list[float] | None:
    v = v.replace([np.inf, -np.inf], np.nan).dropna()
    if len(v) < MIN_PEERS:
        return None
    return [round(float(x), 6) for x in np.quantile(v.values, QS)]


def distributions(m, values: pd.DataFrame, peers: set[str], pop: pd.DataFrame | None) -> list[dict]:
    """values: geo_id, period, value for one layer and level. pop: geo_id, year, value (for per1k)."""
    v = values[values["geo_id"].isin(peers)]
    end = end_period(v)
    if end is None:
        return []
    at_end = v[v["period"] == end].set_index("geo_id")["value"]
    out = []
    for stat in stats_for(m):
        if stat == "level":
            q = quantiles(at_end)
            if q:
                out.append({"stat": "level", "years": 0, "end_period": end, "start_period": None, "peers": len(at_end), "q": q})
        elif stat == "per1k":
            if pop is None:
                continue
            p = pop[pop["year"] == end.year].set_index("geo_id")["value"]
            x = (1000 * at_end / p.reindex(at_end.index)).where(lambda s: s.notna())
            q = quantiles(x)
            if q:
                out.append({"stat": "per1k", "years": 0, "end_period": end, "start_period": None, "peers": int(x.notna().sum()), "q": q})
        else:
            periods = sorted(v["period"].unique())
            for yrs in windows_for(m):
                start = start_period(periods, end, yrs)
                if start is None:
                    continue
                s = v[v["period"] == start].set_index("geo_id")["value"]
                s, e = s.align(at_end, join="inner")
                g = growth_stat(s, e, start, end, m.growth)
                q = quantiles(g)
                if q:
                    out.append({"stat": "growth", "years": yrs, "end_period": end, "start_period": start,
                                "peers": int(g.notna().sum()), "q": q})
    return out


def latest(conn, metric_id: str, level: str) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute("""select g.geo_id, v.period, v.value from core.latest_values(%s) v
                       join core.geography g using (geo_key) where g.level = %s and v.value is not null""",
                    (metric_id, level))
        return pd.DataFrame(cur.fetchall(), columns=["geo_id", "period", "value"])


def peer_sets(conn) -> tuple[dict[str, set[str]], pd.DataFrame]:
    """Peers per level, and population by place and year (for per-1,000 flows)."""
    frames = [f.assign(level=lv) for lv in LEVELS if len(f := latest(conn, "pop_total", lv))]
    pop = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["geo_id", "period", "value", "level"])
    pop["year"] = pd.to_datetime(pop["period"]).dt.year
    last = pop.sort_values("period").groupby("geo_id").tail(1)
    peers = {}
    for lv in LEVELS:
        x = last[last["level"] == lv]
        peers[lv] = set(x["geo_id"]) if lv == "state" else set(x.loc[x["value"] >= FLOOR, "geo_id"])
    return peers, pop[["geo_id", "year", "value"]].groupby(["geo_id", "year"], as_index=False)["value"].mean()


def run(conn, changed: set[str] | None = None) -> dict:
    """Rebuild peer distributions for layers whose source changed (all layers when changed is None or the
    population changed, since that moves the peer set)."""
    reg = registry.load()
    with conn.cursor() as cur:
        cur.execute("select distinct metric_id from core.peer_dist")
        have = {r[0] for r in cur.fetchall()}
    pop_source = reg.metrics["pop_total"].source if "pop_total" in reg.metrics else None
    rebuild_all = changed is None or (pop_source in changed)
    peers, pop = peer_sets(conn)
    done = 0
    for m in reg.metrics.values():
        if m.status != "live" or not m.active:
            continue
        levels = [lv for lv in LEVELS if lv in m.levels]
        if not levels:
            continue
        if not rebuild_all and m.metric_id in have and m.source not in (changed or set()) and m.source != "overlay":
            continue
        rows = []
        for lv in levels:
            for d in distributions(m, latest(conn, m.metric_id, lv), peers[lv], pop):
                rows.append((m.metric_id, lv, d["stat"], d["years"], d["end_period"], d["start_period"], d["peers"], d["q"]))
        with conn.cursor() as cur:
            cur.execute("delete from core.peer_dist where metric_id = %s", (m.metric_id,))
            if rows:
                cur.executemany("""insert into core.peer_dist (metric_id, level, stat, years, end_period, start_period, peers, q)
                                   values (%s, %s, %s, %s, %s, %s, %s, %s)""", rows)
        conn.commit()
        done += 1
    return {"layers": done, "peers": {lv: len(p) for lv, p in peers.items()}}
