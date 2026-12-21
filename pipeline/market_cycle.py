"""Market cycle view: where each metro sits in the multifamily rent and supply cycle (the Screen tab's first view).

Built from the rent growth study's findings (studies/rent_growth/README.md): recent rent momentum was the best single
predictor of the next 3 years, and heavy apartment supply was what turned winners into losers in 2021-23. Per metro
with 100,000+ residents, from layers Overlay already loads:

  mf_rent_3m / 6m (annualised) / 12m   Zillow multifamily asking rent (ZORI, multifamily), % change to the latest month
  rent_vs_peak                         latest multifamily rent vs its highest month in the last 5 years
  pipeline_pct                         5+ unit permits in the last 2 years ÷ housing units (ACS), roughly what delivers next
  permits_vs_peak                      5+ unit permits in the latest year vs the 2021-23 peak year
  gross_yield                          Zillow rent (all homes) × 12 ÷ Zillow home value; a gross figure, not a cap rate
  jobs_12m, pop_1y                     payroll jobs (BLS CES) and population (Census) growth, for context

The app labels each metro (core, contrarian, wait, watch) from these columns; the rules live in web/src/MarketCycle.tsx
so they can change without a data run. Written to core.market_cycle, read through mm_market_cycle().
"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

FLOOR = 100_000
PEAK_YEARS = (2021, 2022, 2023)


def _series(conn, metric_id: str) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute("""select g.geo_id, v.period, v.value from core.latest_values(%s) v
                       join core.geography g using (geo_key) where g.level = 'cbsa' and v.value is not null""",
                    (metric_id,))
        return pd.DataFrame(cur.fetchall(), columns=["geo_id", "period", "value"])


def _wide(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()
    w = df.pivot_table(index="period", columns="geo_id", values="value")
    w.index = pd.to_datetime(w.index)
    return w.sort_index()


def _change(w: pd.DataFrame, months: int, annualise: bool) -> pd.Series:
    """% change from `months` before the latest month to the latest month (per metro, its own latest month)."""
    if w.empty:
        return pd.Series(dtype=float)
    end = w.index.max()
    start = end - pd.DateOffset(months=months)
    if start not in w.index:
        return pd.Series(np.nan, index=w.columns)
    r = w.loc[end] / w.loc[start]
    return 100 * ((r ** (12 / months)) - 1 if annualise else r - 1)


def compute(series: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, dict]:
    """series: metric_id -> (geo_id, period, value) at metro level. Returns one row per metro and the as-of dates."""
    pop = series["pop_total"].sort_values("period")
    last_pop = pop.groupby("geo_id").tail(1).set_index("geo_id")["value"]
    pop_w = _wide(pop)
    places = last_pop[last_pop >= FLOOR].index

    mf = _wide(series.get("zori_mf", pd.DataFrame(columns=["geo_id", "period", "value"])))
    out = pd.DataFrame(index=places)
    out["pop"] = last_pop.reindex(places)
    if not mf.empty:
        out["mf_rent_3m"] = _change(mf, 3, True)
        out["mf_rent_6m"] = _change(mf, 6, True)
        out["mf_rent_12m"] = _change(mf, 12, False)
        recent = mf[mf.index > mf.index.max() - pd.DateOffset(years=5)]
        out["rent_vs_peak"] = 100 * (mf.loc[mf.index.max()] / recent.max() - 1)

    permits = _wide(series.get("permits_units_5plus", pd.DataFrame(columns=["geo_id", "period", "value"])))
    units = series.get("acs_housing_units", pd.DataFrame(columns=["geo_id", "period", "value"])).sort_values("period")
    if not permits.empty:
        last2 = permits.iloc[-2:].sum(min_count=2)
        stock = units.groupby("geo_id").tail(1).set_index("geo_id")["value"] if len(units) else pd.Series(dtype=float)
        out["pipeline_pct"] = 100 * last2 / stock.reindex(last2.index)
        peak = permits[permits.index.year.isin(PEAK_YEARS)].max()
        out["permits_vs_peak"] = 100 * (permits.iloc[-1] / peak.where(peak > 0) - 1)
        out["permits_latest"] = permits.iloc[-1]

    zori, zhvi = _wide(series.get("zori", pd.DataFrame())), _wide(series.get("zhvi", pd.DataFrame()))
    if not zori.empty and not zhvi.empty:
        m = min(zori.index.max(), zhvi.index.max())
        out["gross_yield"] = 100 * 12 * zori.loc[:m].iloc[-1] / zhvi.loc[:m].iloc[-1]

    jobs = _wide(series.get("ces_payroll_jobs", pd.DataFrame()))
    if not jobs.empty:
        out["jobs_12m"] = _change(jobs, 12, False)
    if len(pop_w) >= 2:
        out["pop_1y"] = 100 * (pop_w.iloc[-1] / pop_w.iloc[-2] - 1)

    out = out.replace([np.inf, -np.inf], np.nan)
    asof = {
        "mf_rent": mf.index.max().date().isoformat() if not mf.empty else None,
        "permits": str(permits.index.max().year) if not permits.empty else None,
        "housing_units": str(pd.to_datetime(units["period"]).max().year) if len(units) else None,
        "jobs": jobs.index.max().date().isoformat() if not jobs.empty else None,
        "pop": pop_w.index.max().date().isoformat() if len(pop_w) else None,
    }
    return out, asof


COLS = ["pop", "mf_rent_3m", "mf_rent_6m", "mf_rent_12m", "rent_vs_peak", "pipeline_pct", "permits_vs_peak",
        "permits_latest", "gross_yield", "jobs_12m", "pop_1y"]


def run(conn) -> dict:
    ids = ["pop_total", "zori_mf", "zori", "zhvi", "permits_units_5plus", "acs_housing_units", "ces_payroll_jobs"]
    series = {m: _series(conn, m) for m in ids}
    if series["pop_total"].empty:
        return {"metros": 0}
    df, asof = compute(series)
    df = df.reindex(columns=COLS)
    with conn.cursor() as cur:
        cur.execute("delete from core.market_cycle")
        with cur.copy(f"copy core.market_cycle (geo_id, {', '.join(COLS)}) from stdin") as cp:
            for gid, r in df.iterrows():
                cp.write_row([gid, *[None if pd.isna(v) else round(float(v), 4) for v in r.values]])
        cur.execute("""insert into core.market_cycle_meta (id, asof, updated_at) values (1, %s::jsonb, now())
                       on conflict (id) do update set asof = excluded.asof, updated_at = now()""",
                    (pd.Series(asof).to_json(),))
    conn.commit()
    return {"metros": len(df), "asof": asof}
