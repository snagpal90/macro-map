"""Rank-IC study, Fama-MacBeth, and walk-forward out-of-sample tests. Writes CSVs + a JSON summary."""
import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge

warnings.filterwarnings("ignore")
OUT = Path(sys.argv[1])
P = pd.read_parquet(OUT / "panel.parquet")
P["log_pop"] = np.log(P["pop"])
P = P[P["pop"] >= 250_000].copy()

GROUPS = {
    "Momentum": ["rent_g1", "rent_g3", "value_g1", "value_g3", "hpi_g1", "hpi_g3", "hpi_g5"],
    "Demand": ["pop_g1", "pop_g3", "dom_mig_rate", "dom_mig_rate_3y", "intl_mig_rate", "jobs_g1", "jobs_g3",
               "jobs_q1_yoy", "wage_g1", "bea_jobs_g3", "income_g3"],
    "Supply": ["permits_3y_per_1k", "permits5_3y_per_1k", "permits_trend", "pop_per_permit", "listings_yoy",
               "listings_per_1k", "days_on_market", "price_cut_share", "rental_vacancy"],
    "Valuation": ["gross_yield", "rent_to_income", "price_to_income", "pc_income"],
    "Structure": ["log_pop", "age_25_44_share", "age_65_plus_share", "renter_share", "bachelors_share", "wfh_share"],
}
FEATS = [f for g in GROUPS.values() for f in g]
GROUP_OF = {f: g for g, fs in GROUPS.items() for f in fs}
STATIC = {"renter_share", "bachelors_share", "wfh_share", "rental_vacancy"}  # 2017-21 ACS snapshot: look-ahead before 2022


def ic_table(target, years, neutral=False):
    rows = []
    for y in years:
        d = P[P.year == y]
        if neutral:  # remove region-year means from both sides
            d = d.copy()
            for c in FEATS + [target]:
                d[c] = d[c] - d.groupby("region")[c].transform("median")
        for f in FEATS:
            x = d[[f, target]].dropna()
            if len(x) >= 40 and x[f].nunique() > 5:
                rows.append({"feature": f, "year": y, "ic": x[f].rank().corr(x[target].rank()), "n": len(x)})
    return pd.DataFrame(rows)


def summarize(ic):
    s = ic.groupby("feature").agg(mean_ic=("ic", "mean"), sd=("ic", "std"), years=("ic", "size"),
                                  pos=("ic", lambda v: (v > 0).mean()), min_ic=("ic", "min"), max_ic=("ic", "max"),
                                  n=("n", "median"))
    s["consistency"] = np.where(s.mean_ic >= 0, s.pos, 1 - s.pos)  # share of years with the average's sign
    s["ic_ir"] = s.mean_ic / s.sd
    s["group"] = s.index.map(GROUP_OF)
    return s.sort_values("mean_ic", key=abs, ascending=False)


results = {}
specs = {
    "rent_3y": ("y_rent_3y", range(2015, 2024)),
    "rent_1y": ("y_rent_1y", range(2015, 2026)),
    "rentmf_3y": ("y_rentmf_3y", range(2015, 2024)),
    "hpi_3y": ("y_hpi_3y", range(2010, 2023)),
}
for name, (tgt, yrs) in specs.items():
    ic = ic_table(tgt, yrs)
    ic.to_csv(OUT / f"ic_by_year_{name}.csv", index=False)
    s = summarize(ic)
    s.to_csv(OUT / f"ic_summary_{name}.csv")
    sn = summarize(ic_table(tgt, yrs, neutral=True))
    sn.to_csv(OUT / f"ic_summary_{name}_region_neutral.csv")
    results[name] = {"n_metros_median": int(P[P.year.isin(yrs)].dropna(subset=[tgt]).groupby("year").size().median())}
    print(f"\n==== {name} ({tgt}) ====")
    print(s.join(sn[["mean_ic"]].rename(columns={"mean_ic": "neutral_ic"}))
          [["group", "mean_ic", "neutral_ic", "sd", "consistency", "years", "n"]].round(3).to_string())

# ---------- Fama-MacBeth on rank scores (one combined model, rent 3y) ----------
def rank_scores(d, cols):
    return d[cols].rank(pct=True).fillna(0.5) - 0.5


def fama_macbeth(target, years, cols):
    coefs = []
    for y in years:
        d = P[P.year == y].dropna(subset=[target])
        if len(d) < 60:
            continue
        X = rank_scores(d, cols)
        yv = d[target].rank(pct=True) - 0.5
        b = np.linalg.lstsq(np.c_[np.ones(len(X)), X.values], yv.values, rcond=None)[0][1:]
        coefs.append(pd.Series(b, index=cols, name=y))
    C = pd.DataFrame(coefs)
    return pd.DataFrame({"mean_coef": C.mean(), "sd": C.std(), "t_naive": C.mean() / C.std() * np.sqrt(len(C)),
                         "pos": (C > 0).mean()}), C


FM_COLS = ["rent_g1", "value_g3", "gross_yield", "pop_g1", "dom_mig_rate", "jobs_q1_yoy", "permits5_3y_per_1k",
           "listings_yoy", "pc_income", "log_pop", "age_25_44_share"]
fm, fmc = fama_macbeth("y_rent_3y", range(2016, 2024), FM_COLS)
fm.to_csv(OUT / "fama_macbeth_rent_3y.csv"); fmc.to_csv(OUT / "fama_macbeth_rent_3y_by_year.csv")
print("\n==== Fama-MacBeth, rent 3y (rank on rank) ====\n", fm.round(3).to_string())

# ---------- Walk-forward out of sample ----------
def evaluate(pred, d, target):
    x = pd.DataFrame({"p": pred, "y": d[target].values}).dropna()
    q = pd.qcut(x.p.rank(method="first"), 5, labels=False)
    return {"ic": x.p.rank().corr(x.y.rank()), "top_minus_bottom": x.y[q == 4].mean() - x.y[q == 0].mean(),
            "top_q": x.y[q == 4].mean(), "all": x.y.mean(), "n": len(x)}


def walk_forward(target, test_years, horizon, cols, baseline):
    out = []
    for T in test_years:
        train = P[(P.year <= T - horizon) & P[target].notna()]
        test = P[(P.year == T) & P[target].notna()]
        if train.year.nunique() < 1 or len(test) < 50:
            continue
        # per-year rank transforms so eras with different levels are comparable
        Xtr = pd.concat([rank_scores(g, cols) for _, g in train.groupby("year")])
        ytr = pd.concat([g[target].rank(pct=True) - 0.5 for _, g in train.groupby("year")])
        Xte = rank_scores(test, cols)
        res = {"year": T, "train_years": f"{train.year.min()}-{train.year.max()}"}
        res["baseline"] = evaluate(test[baseline].values, test, target)
        ridge = Ridge(alpha=5.0).fit(Xtr, ytr)
        res["ridge"] = evaluate(ridge.predict(Xte), test, target)
        gb = HistGradientBoostingRegressor(max_depth=3, max_iter=150, learning_rate=0.05, min_samples_leaf=20)
        res["gbm"] = evaluate(gb.fit(Xtr, ytr).predict(Xte), test, target)
        # simple composite: signals whose training IC is consistent, equal-weighted with sign
        ics = {c: np.mean([g[c].rank().corr(g[target].rank()) for _, g in train.groupby("year") if g[c].notna().sum() > 40])
               for c in cols}
        keep = {c: np.sign(v) for c, v in ics.items() if abs(v) >= 0.10}
        comp = sum(Xte[c] * s for c, s in keep.items()) if keep else Xte[baseline]
        res["composite"] = evaluate(np.asarray(comp), test, target)
        res["composite_signals"] = {c: int(s) for c, s in keep.items()}
        out.append(res)
    return out


WF_COLS = ["rent_g1", "rent_g3", "value_g1", "value_g3", "gross_yield", "rent_to_income", "pop_g1", "pop_g3",
           "dom_mig_rate", "intl_mig_rate", "jobs_g1", "jobs_q1_yoy", "wage_g1", "income_g3", "permits_3y_per_1k",
           "permits5_3y_per_1k", "permits_trend", "listings_yoy", "days_on_market", "price_cut_share", "pc_income",
           "log_pop", "age_25_44_share", "age_65_plus_share"]
wf = {
    "rent_3y": walk_forward("y_rent_3y", range(2018, 2024), 3, WF_COLS, "rent_g1"),
    "rent_1y": walk_forward("y_rent_1y", range(2017, 2026), 1, WF_COLS, "rent_g1"),
    "rentmf_3y": walk_forward("y_rentmf_3y", range(2018, 2024), 3, WF_COLS, "rent_g1"),
}
HPI_COLS = ["hpi_g1", "hpi_g3", "hpi_g5", "value_g3", "price_to_income", "pop_g1", "pop_g3", "dom_mig_rate",
            "intl_mig_rate", "bea_jobs_g3", "income_g3", "permits_3y_per_1k", "permits_trend", "pc_income", "log_pop",
            "age_25_44_share", "age_65_plus_share"]
wf["hpi_3y"] = walk_forward("y_hpi_3y", range(2014, 2023), 3, HPI_COLS, "hpi_g1")
for k, v in wf.items():
    print(f"\n==== walk-forward {k} ====")
    for r in v:
        print(r["year"], r["train_years"], " ".join(
            f"{m}: ic={r[m]['ic']:+.2f} spread={r[m]['top_minus_bottom']*100:+.1f}pp" for m in ("baseline", "ridge", "gbm", "composite")))
    for m in ("baseline", "ridge", "gbm", "composite"):
        print(f"  {m:9s} mean OOS IC {np.mean([r[m]['ic'] for r in v]):+.3f}  mean top-bottom quintile "
              f"{np.mean([r[m]['top_minus_bottom'] for r in v])*100:+.1f}pp  beats baseline "
              f"{np.mean([r[m]['ic'] > r['baseline']['ic'] for r in v]):.0%}")
json.dump(wf, open(OUT / "walk_forward.json", "w"), indent=1, default=float)

# full-sample ridge weights (for the recommended score), rent 3y, all origins
train = P[P.y_rent_3y.notna()]
Xtr = pd.concat([rank_scores(g, WF_COLS) for _, g in train.groupby("year")])
ytr = pd.concat([g["y_rent_3y"].rank(pct=True) - 0.5 for _, g in train.groupby("year")])
w = pd.Series(Ridge(alpha=5.0).fit(Xtr, ytr).coef_, index=WF_COLS).sort_values(key=abs, ascending=False)
w.to_csv(OUT / "ridge_weights_rent_3y.csv")
print("\n==== full-sample ridge weights (rent 3y) ====\n", w.round(3).to_string())
