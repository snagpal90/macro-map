import sys, numpy as np, pandas as pd, warnings
from sklearn.linear_model import LinearRegression
warnings.filterwarnings("ignore")
O = sys.argv[1]
P = pd.read_parquet(O + "/panel.parquet"); P["log_pop"] = np.log(P["pop"]); P = P[P["pop"] >= 250_000]
def rs(s): return s.rank(pct=True).fillna(0.5) - 0.5
LEAN = ["rent_g1", "listings_yoy", "permits5_3y_per_1k", "pc_income", "age_25_44_share"]
def wf(target, years, h, cols):
    rows = []
    for T in years:
        tr = P[(P.year <= T - h) & P[target].notna()]; te = P[(P.year == T) & P[target].notna()]
        X = pd.concat([g[cols].apply(rs) for _, g in tr.groupby("year")]); y = pd.concat([rs(g[target]) for _, g in tr.groupby("year")])
        p = pd.Series(LinearRegression().fit(X, y).predict(te[cols].apply(rs)), index=te.index)
        q = pd.qcut(p.rank(method="first"), 5, labels=False)
        rows.append({"year": T, "ic": p.rank().corr(te[target].rank()), "top_minus_bottom": te[target][q == 4].mean() - te[target][q == 0].mean(),
                     "top_minus_all": te[target][q == 4].mean() - te[target].mean()})
    return pd.DataFrame(rows).set_index("year")
out = {}
for target, yrs, h in (("y_rent_1y", range(2017, 2026), 1), ("y_rent_3y", range(2019, 2024), 3), ("y_rentmf_3y", range(2019, 2024), 3)):
    m = wf(target, yrs, h, ["rent_g1"]); l = wf(target, yrs, h, LEAN)
    t = m.add_prefix("mom_").join(l.add_prefix("lean_")); out[target] = t
    print("\n==", target); print(t.round(3).to_string()); print(t.mean().round(3).to_string())
pd.concat(out).to_csv(O + "/lean_vs_momentum.csv")
# fixed equal-weight lean score (no fitting) as sanity
for target in ("y_rent_3y", "y_rent_1y", "y_rentmf_3y"):
    r = []
    for y, g in P[P[target].notna()].groupby("year"):
        s = rs(g.rent_g1) - rs(g.listings_yoy) - rs(g.permits5_3y_per_1k) - rs(g.pc_income) - rs(g.age_25_44_share)
        r.append((y, s.rank().corr(g[target].rank()), rs(g.rent_g1).rank().corr(g[target].rank())))
    print(target, "equal-weight lean IC by year:", [(a, round(b, 2), round(c, 2)) for a, b, c in r])
# CPI cross-check
import re
cp = pd.read_csv(O + "/cpi_rent.csv", dtype={"cbsa": str})
cp["Annual"] = pd.to_numeric(cp.Annual.astype(str).str.extract(r"([\d.]+)")[0], errors="coerce")
cp["Year"] = pd.to_numeric(cp.Year, errors="coerce")
cpa = cp.pivot_table(index="Year", columns="cbsa", values="Annual")
geo = pd.read_csv(O + "/geo.csv", dtype={"cbsa": str})
def key(t):
    c, s = t.rsplit(",", 1); return c.split("-")[0].split("/")[0].strip().lower() + ", " + s.strip().split("-")[0].lower()
k2c = {key(t): c for c, t in zip(geo.cbsa, geo.title)}
z = pd.read_csv(sys.argv[2]); z = z[z.RegionType == "msa"]; z["cbsa"] = z.RegionName.map(lambda n: k2c.get(key(n)))
dates = [c for c in z.columns if re.match(r"\d{4}-", c)]
zl = z.dropna(subset=["cbsa"]).set_index("cbsa")[dates].T; zl.index = pd.to_datetime(zl.index)
za = zl.groupby(zl.index.year).mean()
cols = [c for c in cpa.columns if c in za.columns]
gz = np.log(za[cols]).diff(); gc = np.log(cpa[cols]).diff()
print("\nCPI cross-check metros:", len(cols))
for lag in (0, 1, 2):
    pair = pd.concat([gz.shift(lag).stack(), gc.stack()], axis=1).dropna()
    print(f"pooled corr, ZORI yoy leading CPI rent yoy by {lag}y: {pair.corr().iloc[0,1]:.2f} (n={len(pair)})")
for a, b in ((2016, 2019), (2019, 2022), (2022, 2025)):
    xz = np.log(za.loc[b, cols] / za.loc[a, cols]); xc = np.log(cpa.loc[b, cols] / cpa.loc[a, cols])
    xc1 = np.log(cpa.loc[min(b+1, 2025), cols] / cpa.loc[min(a+1, 2025), cols])
    print(f"{a}-{b}: rank corr ZORI vs CPI same window {xz.rank().corr(xc.rank()):.2f}; vs CPI one year later {xz.rank().corr(xc1.rank()):.2f}; ZORI median {xz.median():.3f} CPI median {xc.median():.3f}")
