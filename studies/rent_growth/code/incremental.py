import sys, numpy as np, pandas as pd, warnings
from sklearn.linear_model import LinearRegression
warnings.filterwarnings("ignore")
P = pd.read_parquet(sys.argv[1] + "/panel.parquet"); P["log_pop"] = np.log(P["pop"]); P = P[P["pop"] >= 250_000]
cands = ["value_g1","hpi_g1","rent_g3","pop_g1","pop_g3","dom_mig_rate","intl_mig_rate","jobs_g1","jobs_q1_yoy","wage_g1","income_g3",
         "permits_3y_per_1k","permits5_3y_per_1k","permits_trend","pop_per_permit","listings_yoy","listings_per_1k","days_on_market",
         "price_cut_share","gross_yield","rent_to_income","price_to_income","pc_income","log_pop","age_25_44_share","age_65_plus_share",
         "renter_share","bachelors_share","wfh_share","rental_vacancy"]
def rs(s): return s.rank(pct=True).fillna(0.5) - 0.5
def oos(target, years, h, cols):
    out = []
    for T in years:
        tr = P[(P.year <= T - h) & P[target].notna()]; te = P[(P.year == T) & P[target].notna()]
        X = pd.concat([g[cols].apply(rs) for _, g in tr.groupby("year")]); y = pd.concat([rs(g[target]) for _, g in tr.groupby("year")])
        m = LinearRegression().fit(X, y); p = m.predict(te[cols].apply(rs))
        out.append(pd.Series(p, index=te.index).rank().corr(te[target].rank()))
    return np.array(out)
for target, years, h in (("y_rent_1y", range(2017, 2026), 1), ("y_rent_3y", range(2018, 2024), 3), ("y_rentmf_3y", range(2018, 2024), 3), ("y_hpi_3y", range(2014, 2023), 3)):
    base_col = "hpi_g1" if "hpi" in target else "rent_g1"
    base = oos(target, years, h, [base_col]); rows = []
    for c in cands:
        if c == base_col: continue
        d = oos(target, years, h, [base_col, c]) - base
        rows.append((c, np.nanmean(d), (d[~np.isnan(d)] > 0).mean()))
    r = pd.DataFrame(rows, columns=["added_layer", "oos_ic_gain", "share_years_better"]).sort_values("oos_ic_gain", ascending=False)
    print(f"\n== {target}: momentum-only OOS IC {np.nanmean(base):+.3f} by year {np.round(base,2)}"); print(r.round(3).to_string(index=False))
    r.to_csv(f"{sys.argv[1]}/incremental_{target}.csv", index=False)
# yield vs growth
d = P[P.y_rent_3y.notna() & P.gross_yield.notna()].copy()
d["q"] = d.groupby("year").gross_yield.transform(lambda s: pd.qcut(s.rank(method="first"), 5, labels=False))
print(d.groupby("q")[["gross_yield","y_rent_3y"]].mean().assign(y3=lambda x: x.y_rent_3y/3).round(4))
d = P[P.y_rent_3y.notna()]
print(d.groupby("year").y_rent_3y.agg(["median","std","count"]).round(3))
