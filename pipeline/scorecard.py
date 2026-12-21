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

Screen values: the same statistics, place by place, for every state and every metro and county with 100,000+
residents, written to core.screen_value (with populations in core.screen_place). The Screen tab filters on them with
mm_screen, which ranks places against the others above the floor the user picks.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import registry

LEVELS = ("state", "cbsa", "county")
FLOOR = 250_000                      # residents, for metros and counties
SCREEN_FLOOR = 100_000               # smallest metro or county the Screen tab can include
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


def place_stats(m, values: pd.DataFrame, peers: set[str], places: set[str], pop: pd.DataFrame | None) -> list[dict]:
    """Each statistic for every place in `places`, with end (and start) periods chosen from the peers' coverage.
    values: geo_id, period, value for one layer and level. pop: geo_id, year, value (for per1k)."""
    v_peer = values[values["geo_id"].isin(peers)]
    end = end_period(v_peer)
    if end is None:
        return []
    v = values[values["geo_id"].isin(places | peers)]
    at_end = v[v["period"] == end].set_index("geo_id")["value"]
    out = []
    for stat in stats_for(m):
        if stat == "level":
            out.append({"stat": "level", "years": 0, "end_period": end, "start_period": None, "values": at_end})
        elif stat == "per1k":
            if pop is None:
                continue
            p = pop[pop["year"] == end.year].set_index("geo_id")["value"]
            out.append({"stat": "per1k", "years": 0, "end_period": end, "start_period": None,
                        "values": (1000 * at_end / p.reindex(at_end.index))})
        else:
            periods = sorted(v_peer["period"].unique())
            for yrs in windows_for(m):
                start = start_period(periods, end, yrs)
                if start is None:
                    continue
                st = v[v["period"] == start].set_index("geo_id")["value"]
                st, e = st.align(at_end, join="inner")
                out.append({"stat": "growth", "years": yrs, "end_period": end, "start_period": start,
                            "values": growth_stat(st, e, start, end, m.growth)})
    for d in out:
        d["values"] = d["values"].replace([np.inf, -np.inf], np.nan).dropna()
    return out


def distributions(m, values: pd.DataFrame, peers: set[str], pop: pd.DataFrame | None,
                  stats: list[dict] | None = None) -> list[dict]:
    """values: geo_id, period, value for one layer and level. pop: geo_id, year, value (for per1k)."""
    out = []
    for d in stats if stats is not None else place_stats(m, values, peers, set(), pop):
        x = d["values"][d["values"].index.isin(peers)]
        q = quantiles(x)
        if q:
            out.append({k: d[k] for k in ("stat", "years", "end_period", "start_period")} | {"peers": len(x), "q": q})
    return out


def latest(conn, metric_id: str, level: str) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute("""select g.geo_id, v.period, v.value from core.latest_values(%s) v
                       join core.geography g using (geo_key) where g.level = %s and v.value is not null""",
                    (metric_id, level))
        return pd.DataFrame(cur.fetchall(), columns=["geo_id", "period", "value"])


def peer_sets(conn) -> tuple[dict[str, set[str]], pd.DataFrame]:
    """Peers per level, and population by place and year (for per-1,000 flows). Also writes core.screen_place."""
    frames = [f.assign(level=lv) for lv in LEVELS if len(f := latest(conn, "pop_total", lv))]
    pop = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["geo_id", "period", "value", "level"])
    pop["year"] = pd.to_datetime(pop["period"]).dt.year
    last = pop.sort_values("period").groupby("geo_id").tail(1)
    peers = {}
    for lv in LEVELS:
        x = last[last["level"] == lv]
        peers[lv] = set(x["geo_id"]) if lv == "state" else set(x.loc[x["value"] >= FLOOR, "geo_id"])
    screen = last[(last["level"] == "state") | (last["value"] >= SCREEN_FLOOR)]
    with conn.cursor() as cur:
        cur.execute("delete from core.screen_place")
        with cur.copy("copy core.screen_place (level, geo_id, pop, pop_period) from stdin") as cp:
            for r in screen.itertuples():
                cp.write_row((r.level, r.geo_id, float(r.value), r.period))
    conn.commit()
    places = {lv: set(screen.loc[screen["level"] == lv, "geo_id"]) for lv in LEVELS}
    peers["_screen"] = places  # type: ignore[assignment]
    return peers, pop[["geo_id", "year", "value"]].groupby(["geo_id", "year"], as_index=False)["value"].mean()


def run(conn, changed: set[str] | None = None) -> dict:
    """Rebuild peer distributions for layers whose source changed (all layers when changed is None or the
    population changed, since that moves the peer set)."""
    reg = registry.load()
    with conn.cursor() as cur:
        cur.execute("select distinct metric_id from core.peer_dist")
        have = {r[0] for r in cur.fetchall()}
        cur.execute("select distinct metric_id from core.screen_value")
        have &= {r[0] for r in cur.fetchall()}     # first run after the Screen tab shipped: fill every layer
    pop_source = reg.metrics["pop_total"].source if "pop_total" in reg.metrics else None
    rebuild_all = changed is None or (pop_source in changed)
    peers, pop = peer_sets(conn)
    places = peers.pop("_screen")  # type: ignore[arg-type]
    done = 0
    for m in reg.metrics.values():
        if m.status != "live" or not m.active:
            continue
        levels = [lv for lv in LEVELS if lv in m.levels]
        if not levels:
            continue
        if not rebuild_all and m.metric_id in have and m.source not in (changed or set()) and m.source != "overlay":
            continue
        rows, svals = [], []
        for lv in levels:
            stats = place_stats(m, latest(conn, m.metric_id, lv), peers[lv], places[lv], pop)
            for d in distributions(m, None, peers[lv], pop, stats):
                rows.append((m.metric_id, lv, d["stat"], d["years"], d["end_period"], d["start_period"], d["peers"], d["q"]))
            for d in stats:
                x = d["values"][d["values"].index.isin(places[lv])]
                svals += [(m.metric_id, lv, d["stat"], d["years"], g, round(float(val), 6), d["end_period"], d["start_period"])
                          for g, val in x.items()]
        with conn.cursor() as cur:
            cur.execute("delete from core.peer_dist where metric_id = %s", (m.metric_id,))
            if rows:
                cur.executemany("""insert into core.peer_dist (metric_id, level, stat, years, end_period, start_period, peers, q)
                                   values (%s, %s, %s, %s, %s, %s, %s, %s)""", rows)
            cur.execute("delete from core.screen_value where metric_id = %s", (m.metric_id,))
            if svals:
                with cur.copy("""copy core.screen_value (metric_id, level, stat, years, geo_id, value, end_period, start_period)
                                 from stdin""") as cp:
                    for r in svals:
                        cp.write_row(r)
        conn.commit()
        done += 1
    return {"layers": done, "peers": {lv: len(p) for lv, p in peers.items()}}
