"""Builds projections.json for the app's Projections tab from the rent growth study's results.

The study (see README.md) asked which Overlay layers predict a metro's rent growth over the next three years.
This script turns its results into one file the app can show:
  * the backtest: each year's rank correlation (IC) of the proposed score and of rent momentum alone
  * what each score quintile went on to do, relative to the median metro (the "projection")
  * how predictive each layer was on its own, and the demand layers whose sign flipped after 2021
  * readings for every metro with 250k+ people: the study's last complete year (end of 2025, with what
    actually happened in the 12 months since) and a fresh reading with the newest monthly data

Usage (from the repo root):
  python studies/rent_growth/export.py                         # end-2025 reading only
  python studies/rent_growth/export.py --zori Metro_zori_uc_sfrcondomfr_sm_month.csv \
      --rdc RDC_Inventory_Core_Metrics_Metro_History.csv       # plus the fresh reading
Zillow: files.zillowstatic.com/research/public_csvs/zori/  Realtor.com: econdata.s3-us-west-2.amazonaws.com/Reports/Core/
The fresh reading takes rent momentum and listings from the newest November; permits, income and age shares
stay at the end-2025 values (they are annual and slow; next vintages arrive during 2027).
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
FLOOR = 250_000

# The proposed score: weights on each layer's percentile rank among metros that year (sign = direction).
WEIGHTS = {"rent_g1": 0.35, "permits5_3y_per_1k": -0.20, "listings_yoy": -0.15, "pc_income": -0.15, "age_25_44_share": -0.15}
LABELS = {
    "rent_g1": "Rent growth, last 12 months (Zillow ZORI)", "rent_g3": "Rent growth, last 3 years",
    "hpi_g1": "Home prices, last 12 months (FHFA)", "hpi_g3": "Home prices, last 3 years (FHFA)", "hpi_g5": "Home prices, last 5 years (FHFA)",
    "value_g1": "Home values, last 12 months (Zillow)", "value_g3": "Home values, last 3 years (Zillow)",
    "permits5_3y_per_1k": "Apartment permits (5+ units), 3 years per 1,000 people", "permits_3y_per_1k": "All permits, 3 years per 1,000 people",
    "permits_trend": "Permits, last 2 years vs 2 before", "pop_per_permit": "Population added per permit",
    "listings_yoy": "For-sale listings, change vs a year ago (Realtor.com)", "listings_per_1k": "For-sale listings per 1,000 people",
    "days_on_market": "Days on market", "price_cut_share": "Share of listings with a price cut", "rental_vacancy": "Rental vacancy (ACS)",
    "pc_income": "Income per person (BEA)", "income_g3": "Income growth, 3 years", "gross_yield": "Gross rent yield (rent / value)",
    "rent_to_income": "Rent to income", "price_to_income": "Price to income",
    "age_25_44_share": "Share of people aged 25-44", "age_65_plus_share": "Share of people aged 65+", "log_pop": "Metro size",
    "bachelors_share": "Bachelor's degree share", "renter_share": "Renter share", "wfh_share": "Work-from-home share",
    "pop_g1": "Population growth, 1 year", "pop_g3": "Population growth, 3 years", "dom_mig_rate": "Domestic migration, 1 year",
    "dom_mig_rate_3y": "Domestic migration, 3 years", "intl_mig_rate": "International migration", "jobs_g1": "Job growth, 1 year (QCEW)",
    "jobs_g3": "Job growth, 3 years (QCEW)", "jobs_q1_yoy": "Job growth, latest quarter vs a year ago", "wage_g1": "Wage growth, 1 year",
    "bea_jobs_g3": "Job growth, 3 years (BEA)",
}
FLIP = ["pop_g3", "dom_mig_rate_3y", "jobs_g3", "permits_3y_per_1k"]


def rs(s: pd.Series) -> pd.Series:
    """Percentile rank centred on zero; a missing value counts as the middle."""
    return s.rank(pct=True).fillna(0.5) - 0.5


def score(g: pd.DataFrame) -> pd.Series:
    return sum(w * rs(g[c]) for c, w in WEIGHTS.items())


def num(x):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) or pd.isna(x) else round(float(x), 5)


def metro_key(title: str) -> str:
    city, states = title.rsplit(",", 1)
    return city.split("-")[0].split("/")[0].strip().lower() + ", " + states.strip().split("-")[0].lower()


def backtest(P: pd.DataFrame) -> tuple[list, list]:
    years, quint = [], []
    for y, g in P[P.y_rent_3y.notna() & P.rent_g1.notna()].groupby("year"):
        s = score(g)
        years.append({"year": int(y), "metros": int(len(g)),
                      "score_ic": num(s.rank().corr(g.y_rent_3y.rank())),
                      "momentum_ic": num(g.rent_g1.rank().corr(g.y_rent_3y.rank())),
                      "median_3y": num(g.y_rent_3y.median())})
        q = pd.qcut(s.rank(method="first"), 5, labels=False)
        rel = (np.exp(g.y_rent_3y - g.y_rent_3y.median()) ** (1 / 3) - 1)  # annualised vs the median metro
        for k in range(5):
            quint.append({"year": int(y), "q": k + 1, "rel": float(rel[q == k].mean())})
    qd = pd.DataFrame(quint)
    by_q = [{"q": int(k), "rel_per_year": num(v.rel.mean()), "worst_year": num(v.rel.min()), "best_year": num(v.rel.max()),
             "years_above_median": num((v.rel > 0).mean())} for k, v in qd.groupby("q")]
    return years, by_q


def metros(g: pd.DataFrame, by_q: list, realized: str | None) -> list:
    g = g[g.rent_g1.notna()].copy()  # no Zillow rent index, no score
    s = score(g)
    g["score_pct"] = (s.rank(pct=True) * 100).round(0)
    g["momentum_pct"] = (g.rent_g1.rank(pct=True) * 100).round(0)
    g["q"] = pd.qcut(s.rank(method="first"), 5, labels=False) + 1
    rel = {d["q"]: d["rel_per_year"] for d in by_q}
    out = []
    for _, r in g.sort_values("score_pct", ascending=False).iterrows():
        out.append({
            "cbsa": r.cbsa, "name": r.title, "region": r.region, "pop": int(r["pop"]),
            "score_pct": int(r.score_pct), "quintile": int(r.q), "expected_rel": rel[int(r.q)],
            "momentum_pct": None if pd.isna(r.momentum_pct) else int(r.momentum_pct),
            "inputs": {c: num(r[c]) for c in WEIGHTS},
            "inputs_pct": {c: None if pd.isna(r[c]) else int(round(100 * g[c].rank(pct=True)[_])) for c in WEIGHTS},
            "realized_1y": num(r[realized]) if realized else None,
        })
    return out


def fresh(P25: pd.DataFrame, zori_path: Path, rdc_path: Path) -> tuple[pd.DataFrame, str]:
    geo = pd.read_csv(RES / "geo.csv", dtype={"cbsa": str})
    k2c = {metro_key(t): c for c, t in zip(geo.cbsa, geo.title)}
    z = pd.read_csv(zori_path)
    z = z[z.RegionType == "msa"].copy()
    z["cbsa"] = z.RegionName.map(lambda n: k2c.get(metro_key(n)) if "," in n else None)
    dates = sorted(c for c in z.columns if re.match(r"\d{4}-\d{2}-\d{2}", c))
    nov = [c for c in dates if c[5:7] == "11"][-1]
    prev = f"{int(nov[:4]) - 1}{nov[4:]}"
    z = z.dropna(subset=["cbsa"]).set_index("cbsa")
    rent_g1 = np.log(z[nov] / z[prev])
    r = pd.read_csv(rdc_path, dtype={"cbsa_code": str}, low_memory=False)
    r = r[pd.to_numeric(r.month_date_yyyymm, errors="coerce") == int(nov[:4] + "11")].set_index("cbsa_code")
    g = P25.copy().set_index("cbsa")
    g["rent_g1"] = rent_g1.reindex(g.index)
    g["listings_yoy"] = pd.to_numeric(r.active_listing_count_yy, errors="coerce").reindex(g.index)
    return g.reset_index(), nov[:7]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zori", type=Path)
    ap.add_argument("--rdc", type=Path)
    ap.add_argument("--out", type=Path, default=HERE / "projections.json")
    a = ap.parse_args()

    P = pd.read_parquet(RES / "panel.parquet")
    P = P[P["pop"] >= FLOOR]
    years, by_q = backtest(P)

    ic = pd.read_csv(RES / "ic_summary_rent_3y.csv")
    layers = [{"id": r.feature, "name": LABELS.get(r.feature, r.feature), "group": r.group, "mean_ic": num(r.mean_ic),
               "same_sign_share": num(r.consistency), "min_ic": num(r.min_ic), "max_ic": num(r.max_ic), "years": int(r.years)}
              for r in ic.itertuples() if r.feature in LABELS]
    iby = pd.read_csv(RES / "ic_by_year_rent_3y.csv")
    flips = [{"id": f, "name": LABELS[f], "by_year": [{"year": int(r.year), "ic": num(r.ic)} for r in iby[iby.feature == f].itertuples()]}
             for f in FLIP]

    last = int(P.year.max())
    g25 = P[P.year == last]
    readings = [{"id": str(last), "label": f"End of {last} (study's latest full year)",
                 "note": f"Inputs as published by December {last}. 'Next 12 months' is the rent growth since then (Zillow, December {last} to November {last + 1}).",
                 "metros": metros(g25, by_q, "y_rent_1y")}]
    if a.zori and a.rdc:
        gf, month = fresh(g25, a.zori, a.rdc)
        mname = pd.Timestamp(month + "-01").strftime("%B %Y")
        readings.insert(0, {"id": "latest", "label": f"Latest ({pd.Timestamp(month + '-01').strftime('%b %Y')})",
                            "note": f"Rent momentum and listings through {mname}; permits, income and age shares are the end-{last} values.",
                            "metros": metros(gf, by_q, None)})

    ys = [y for y in years if y["score_ic"] is not None]
    doc = {
        "built": date.today().isoformat(), "status": "parked",
        "status_note": "Proposed score from the rent growth study. Not validated out of sample and not part of the map layers.",
        "target": "Zillow observed rent index (ZORI, all rentals), log growth over the next 3 years from December",
        "universe": f"Metros with {FLOOR:,}+ people",
        "weights": [{"id": c, "name": LABELS[c], "weight": w} for c, w in WEIGHTS.items()],
        "summary": {"score_ic": num(np.mean([y["score_ic"] for y in ys])), "momentum_ic": num(np.mean([y["momentum_ic"] for y in ys])),
                    "score_worst": num(min(y["score_ic"] for y in ys)), "momentum_worst": num(min(y["momentum_ic"] for y in ys)),
                    "years": f"{ys[0]['year']}-{ys[-1]['year']}"},
        "backtest": years, "quintiles": by_q, "layers": layers, "flips": flips, "readings": readings,
        "caveats": [
            "The weights were chosen after seeing these results, so the backtest flatters the score. Treat it as a hypothesis.",
            "Only 8 start years, and 3-year windows overlap, so there are only about 3 independent periods.",
            "Projections are relative: what the score's quintile did vs the median metro on average, not a forecast of rent levels.",
            "ZORI is an asking-rent index for new leases, weighted to listed units, not in-place rents.",
            "Demand layers (population, migration, jobs) helped before 2021 and hurt after, when supply caught up. Nothing here models that switch.",
        ],
    }
    a.out.write_text(json.dumps(doc, separators=(",", ":")))
    print(f"wrote {a.out} ({a.out.stat().st_size / 1024:.0f} KB): {len(readings)} readings, {len(readings[0]['metros'])} metros")
    print(json.dumps(doc["summary"]), json.dumps(by_q))


if __name__ == "__main__":
    main()
