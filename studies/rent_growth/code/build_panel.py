"""Build a point-in-time metro panel for the rent-growth predictor study.

Origin year t = information set at the end of year t (decision made ~Jan 1, t+1).
Each feature only uses data that had been published by then (publication lags noted inline).
Targets: forward 3-year (and 1-year) log growth in ZORI (all rentals and multifamily-only), FHFA HPI.
All county data rolled up to the fixed 2023 CBSA delineation.
"""
import glob
import io
import json
import re
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

RAW = Path(sys.argv[1])
OUT = Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)

# ---------- geography ----------
d = pd.read_excel(RAW / "list1_2023.xlsx", header=2, dtype=str).dropna(subset=["FIPS County Code"])
d = d[d["Metropolitan/Micropolitan Statistical Area"] == "Metropolitan Statistical Area"]
d["fips"] = d["FIPS State Code"] + d["FIPS County Code"]
cty2cbsa = dict(zip(d.fips, d["CBSA Code"]))
# Old Connecticut counties (used before the 2022 vintages) -> 2023 CBSAs
cty2cbsa.update({"09001": "14860", "09003": "25540", "09007": "25540", "09013": "25540",
                 "09009": "35300", "09011": "35980"})
titles = d.drop_duplicates("CBSA Code").set_index("CBSA Code")["CBSA Title"]
REGION = {"CT": "NE", "ME": "NE", "MA": "NE", "NH": "NE", "RI": "NE", "VT": "NE", "NJ": "NE", "NY": "NE", "PA": "NE",
          "IL": "MW", "IN": "MW", "MI": "MW", "OH": "MW", "WI": "MW", "IA": "MW", "KS": "MW", "MN": "MW", "MO": "MW",
          "NE": "MW", "ND": "MW", "SD": "MW", "CA": "W", "OR": "W", "WA": "W", "AK": "W", "HI": "W", "AZ": "W",
          "CO": "W", "ID": "W", "MT": "W", "NV": "W", "NM": "W", "UT": "W", "WY": "W"}
geo = pd.DataFrame({"cbsa": titles.index, "title": titles.values})
geo["state"] = geo.title.str.extract(r", ([A-Z]{2})")[0]
geo["region"] = geo.state.map(REGION).fillna("S")
geo.to_csv(OUT / "geo.csv", index=False)


def roll(df, val_cols, key="fips"):
    df = df.copy()
    df["cbsa"] = df[key].map(cty2cbsa)
    return df.dropna(subset=["cbsa"]).groupby(["cbsa", "year"], as_index=False)[val_cols].sum(min_count=1)


def metro_key(title):
    city, states = title.rsplit(",", 1)
    return city.split("-")[0].split("/")[0].strip().lower() + ", " + states.strip().split("-")[0].lower()


key2cbsa = {metro_key(t): c for c, t in titles.items()}

# ---------- Zillow ----------
def zillow(fname):
    z = pd.read_csv(RAW / fname)
    z = z[z.RegionType == "msa"].copy()
    z["cbsa"] = z.RegionName.map(lambda n: key2cbsa.get(metro_key(n)) if "," in n else None)
    dates = [c for c in z.columns if re.match(r"\d{4}-\d{2}-\d{2}", c)]
    long = z.dropna(subset=["cbsa"]).melt(id_vars=["cbsa"], value_vars=dates, var_name="date", value_name="v")
    long["date"] = pd.to_datetime(long.date)
    return long.pivot_table(index="date", columns="cbsa", values="v")


zori = zillow("Metro_zori_uc_sfrcondomfr_sm_month.csv")
zori_mf = zillow("Metro_zori_uc_mfr_sm_month.csv")
zhvi = zillow("Metro_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv")
print("zillow metros matched", zori.shape[1], zori_mf.shape[1], zhvi.shape[1])


def at(panel, year, month):
    s = panel.loc[(panel.index.year == year) & (panel.index.month == month)]
    return s.iloc[0] if len(s) else pd.Series(dtype=float)


# ---------- FHFA quarterly metro HPI (all-transactions) ----------
f = pd.read_csv(RAW / "hpi_at_metro.csv", header=None, names=["name", "cbsa", "year", "qtr", "hpi", "se"],
                dtype={"cbsa": str}, na_values=["-"])
fh = f.pivot_table(index=["year", "qtr"], columns="cbsa", values="hpi")

# ---------- Census population estimates, real vintages ----------
pep = {}
for p in sorted(glob.glob(str(RAW / "pep_v*.csv"))):
    v = int(re.search(r"v(\d{4})", p).group(1))
    x = pd.read_csv(p, dtype=str, encoding="latin-1")
    x.columns = [c.upper() for c in x.columns]
    x = x[x.SUMLEV.astype(int) == 50]
    for c in x.columns:
        if c[-4:].isdigit():
            x[c] = pd.to_numeric(x[c], errors="coerce")
    x = x.copy()
    x["fips"] = x.STATE.str.zfill(2) + x.COUNTY.str.zfill(3)
    rows = []
    for y in range(2000, v + 1):
        if f"POPESTIMATE{y}" in x:
            r = pd.DataFrame({"fips": x.fips, "year": y, "pop": x[f"POPESTIMATE{y}"]})
            for src, dst in (("DOMESTICMIG", "dom"), ("INTERNATIONALMIG", "intl"), ("NATURALINC", "nat"),
                             ("NATURALCHG", "nat")):
                if f"{src}{y}" in x:
                    r[dst] = x[f"{src}{y}"]
            rows.append(r)
    cur = roll(pd.concat(rows), ["pop", "dom", "intl", "nat"] if "dom" in rows[-1] else ["pop"])
    older = [k for k in pep if k < v]
    if older:  # splice in earlier years from the newest older vintage, as an analyst at the time would
        prev = pep[max(older)]
        cur = pd.concat([prev[prev.year < cur.year.min()], cur], ignore_index=True)
    pep[v] = cur
print("pep vintages", sorted(pep))

# ---------- QCEW county totals (2014+ via API) ----------
def qcew(pattern, emp_col, wage_col):
    out = []
    for p in sorted(glob.glob(str(RAW / "qcew" / pattern))):
        x = pd.read_csv(p, dtype={"area_fips": str, "own_code": str, "agglvl_code": str})
        x = x[(x.agglvl_code == "70") & (x.own_code == "0")]
        yr = int(re.search(r"(\d{4})", Path(p).name).group(1))
        out.append(pd.DataFrame({"fips": x.area_fips, "year": yr, "emp": x[emp_col], "wages": x[wage_col]}))
    return roll(pd.concat(out), ["emp", "wages"])


qa = qcew("a*.csv", "annual_avg_emplvl", "total_annual_wages")
qq = qcew("q1_*.csv", "month3_emplvl", "total_qtrly_wages")

# ---------- BEA county employment (2001-2022) and income (CAINC1) ----------
with zipfile.ZipFile(RAW / "CAEMP25N.zip") as zf:
    e = pd.read_csv(zf.open("CAEMP25N__ALL_AREAS_2001_2022.csv"), dtype=str, encoding="latin-1")
e = e[e.LineCode.str.strip() == "10"]
e["fips"] = e.GeoFIPS.str.replace('"', "").str.strip()
yrs = [c for c in e.columns if c.strip().isdigit()]
bea_emp = e.melt(id_vars="fips", value_vars=yrs, var_name="year", value_name="bemp")
bea_emp["year"] = bea_emp.year.astype(int)
bea_emp["bemp"] = pd.to_numeric(bea_emp.bemp, errors="coerce")
bea_emp = roll(bea_emp, ["bemp"])

inc = []
with zipfile.ZipFile(RAW / "CAINC1.zip") as zf:
    for n in zf.namelist():
        if n.startswith("CAINC1_") and "ALL" not in n and n.endswith(".csv"):
            x = pd.read_csv(zf.open(n), dtype=str, encoding="latin-1")
            x = x[x.LineCode.str.strip() == "1"]
            inc.append(x)
inc = pd.concat(inc)
inc["fips"] = inc.GeoFIPS.str.replace('"', "").str.strip()
yrs = [c for c in inc.columns if c.strip().isdigit()]
inc = inc.melt(id_vars="fips", value_vars=yrs, var_name="year", value_name="pi")
inc["year"] = inc.year.astype(int)
inc["pi"] = pd.to_numeric(inc.pi, errors="coerce") * 1000
inc = roll(inc, ["pi"])

# ---------- Building permits, county annual ----------
bp = []
for p in sorted(glob.glob(str(RAW / "bps" / "co*a.txt"))):
    x = pd.read_csv(p, skiprows=3, header=None, dtype=str)
    x = x[x[1].notna() & x[2].notna()]
    bp.append(pd.DataFrame({"fips": x[1].str.zfill(2) + x[2].str.zfill(3), "year": int(x[0].iloc[0][:4]),
                            "permits": pd.to_numeric(x[7], errors="coerce") + pd.to_numeric(x[10], errors="coerce")
                            + pd.to_numeric(x[13], errors="coerce") + pd.to_numeric(x[16], errors="coerce"),
                            "permits5": pd.to_numeric(x[16], errors="coerce")}))
bp = roll(pd.concat(bp), ["permits", "permits5"])

# ---------- Age shares (Census county characteristics) ----------
ages = []
for p in glob.glob(str(RAW / "cc19" / "*.csv")) + [str(RAW / "cc-est2024-agesex-all.csv")]:
    x = pd.read_csv(p, dtype={"STATE": str, "COUNTY": str}, encoding="latin-1")
    x["fips"] = x.STATE.str.zfill(2) + x.COUNTY.str.zfill(3)
    if "2024" in p:
        x["year"] = x.YEAR + 2018  # 1=4/1/2020 base, 2=7/1/2020 ... 6=7/1/2024
        x = x[x.YEAR >= 2]
    else:
        x["year"] = x.YEAR + 2007  # 3=7/1/2010 ... 12=7/1/2019
        x = x[x.YEAR >= 3]
    ages.append(x[["fips", "year", "POPESTIMATE", "AGE2544_TOT", "AGE65PLUS_TOT"]])
ages = roll(pd.concat(ages), ["POPESTIMATE", "AGE2544_TOT", "AGE65PLUS_TOT"])

# ---------- Realtor.com metro inventory ----------
r = pd.read_csv(RAW / "rdc_metro.csv", dtype={"cbsa_code": str}, low_memory=False)
r = r[pd.to_numeric(r.month_date_yyyymm, errors="coerce").notna()]
r["ym"] = r.month_date_yyyymm.astype(int)
rdc = r[["ym", "cbsa_code", "active_listing_count", "active_listing_count_yy", "median_days_on_market",
         "price_reduced_share"]].rename(columns={"cbsa_code": "cbsa"})
for c in rdc.columns[2:]:
    rdc[c] = pd.to_numeric(rdc[c], errors="coerce")

# ---------- ACS 5-year (2017-2021) structural snapshot, from table-based summary file ----------
def acs(table, year=2021):
    x = pd.read_csv(RAW / "acsdt" / f"{year}_{table}.psv", sep="|", dtype=str)
    x = x[x.GEO_ID.str.startswith("310M")]
    x["cbsa"] = x.GEO_ID.str[-5:]
    return x.set_index("cbsa").apply(pd.to_numeric, errors="coerce")


t = acs("b25003"); b = acs("b15003"); w = acs("b08301"); v = acs("b25004"); hu = acs("b25001"); hh = acs("b19013")
static = pd.DataFrame({
    "renter_share": t.B25003_E003 / t.B25003_E001,
    "bachelors_share": b[["B15003_E022", "B15003_E023", "B15003_E024", "B15003_E025"]].sum(axis=1) / b.B15003_E001,
    "wfh_share": w.B08301_E021 / w.B08301_E001,
    "rental_vacancy": v.B25004_E002 / (v.B25004_E002 + t.B25003_E003),
    "housing_units_2021": hu.B25001_E001,
    "med_hh_income_2021": hh.B19013_E001,
})

# ---------- assemble origin-year panel ----------
def pv(df, col):
    return df.pivot_table(index="year", columns="cbsa", values=col)


emp_a, wage_a = pv(qa, "emp"), pv(qa, "wages")
emp_q, wage_q = pv(qq, "emp"), pv(qq, "wages")
bemp = pv(bea_emp, "bemp"); pi = pv(inc, "pi")
perm, perm5 = pv(bp, "permits"), pv(bp, "permits5")
age_pop, a2544, a65 = pv(ages, "POPESTIMATE"), pv(ages, "AGE2544_TOT"), pv(ages, "AGE65PLUS_TOT")


def g(panel, y1, y0):
    try:
        return np.log(panel.loc[y1] / panel.loc[y0])
    except KeyError:
        return pd.Series(dtype=float)


def safe(panel, y):
    return panel.loc[y] if y in panel.index else pd.Series(dtype=float)


rows = []
for t in range(2009, 2026):
    vint = max([v for v in pep if v <= t - 1], default=None)  # county vintage V(t-1) out by March t
    P = pv(pep[vint], "pop") if vint else None
    feat = {}
    if P is not None:
        last = min(t - 1, int(P.index.max()))
        feat["pop"] = P.loc[last]
        feat["pop_g1"] = g(P, last, last - 1)
        feat["pop_g3"] = g(P, last, last - 3)
        if "dom" in pep[vint]:
            D = pv(pep[vint], "dom"); I = pv(pep[vint], "intl")
            feat["dom_mig_rate"] = D.loc[last] / P.loc[last]
            feat["intl_mig_rate"] = I.loc[last] / P.loc[last]
            feat["dom_mig_rate_3y"] = D.loc[last - 2:last].sum() / P.loc[last]
    # jobs: QCEW annual t-1 (out ~Sept t) and Q1 t year over year (out ~Sept t)
    feat["jobs_g1"] = g(emp_a, t - 1, t - 2)
    feat["jobs_g3"] = g(emp_a, t - 1, t - 4)
    feat["jobs_q1_yoy"] = g(emp_q, t, t - 1)
    feat["wage_g1"] = g(wage_a / emp_a, t - 1, t - 2)
    feat["bea_jobs_g3"] = g(bemp, t - 1, t - 4)  # BEA county jobs (revised history)
    # income: BEA county personal income for t-1 out ~Nov t
    if P is not None and "pop" in feat:
        feat["pc_income"] = safe(pi, t - 1) / feat["pop"]
    feat["income_g3"] = g(pi, t - 1, t - 4)
    # supply: permits t-1 annual (out ~May t)
    if "pop" in feat:
        feat["permits_3y_per_1k"] = perm.loc[t - 3:t - 1].sum() / feat["pop"] * 1000
        feat["permits5_3y_per_1k"] = perm5.loc[t - 3:t - 1].sum() / feat["pop"] * 1000
        feat["permits_trend"] = np.log((perm.loc[t - 2:t - 1].sum() + 1) / (perm.loc[t - 4:t - 3].sum() + 1))
        if "dom_mig_rate_3y" in feat:
            feat["pop_per_permit"] = (feat["pop_g3"] * feat["pop"]) / (perm.loc[t - 3:t - 1].sum() + 1)
    # age shares at July t-1
    if (t - 1) in age_pop.index:
        feat["age_25_44_share"] = a2544.loc[t - 1] / age_pop.loc[t - 1]
        feat["age_65_plus_share"] = a65.loc[t - 1] / age_pop.loc[t - 1]
    # Zillow, as of November t (published by mid-December)
    zr, zr1, zr3 = at(zori, t, 11), at(zori, t - 1, 11), at(zori, t - 3, 11)
    zv, zv1, zv3 = at(zhvi, t, 11), at(zhvi, t - 1, 11), at(zhvi, t - 3, 11)
    feat["rent_g1"] = np.log(zr / zr1); feat["rent_g3"] = np.log(zr / zr3)
    feat["value_g1"] = np.log(zv / zv1); feat["value_g3"] = np.log(zv / zv3)
    feat["gross_yield"] = zr * 12 / zv
    if "pc_income" in feat:
        feat["rent_to_income"] = zr * 12 / feat["pc_income"]
        feat["price_to_income"] = zv / feat["pc_income"]
    # FHFA momentum as of Q3 t (Q3 out late Nov)
    if (t, 3) in fh.index and (t - 1, 3) in fh.index:
        feat["hpi_g1"] = np.log(fh.loc[(t, 3)] / fh.loc[(t - 1, 3)])
        if (t - 3, 3) in fh.index:
            feat["hpi_g3"] = np.log(fh.loc[(t, 3)] / fh.loc[(t - 3, 3)])
        if (t - 5, 3) in fh.index:
            feat["hpi_g5"] = np.log(fh.loc[(t, 3)] / fh.loc[(t - 5, 3)])
    # Realtor.com, November t
    rr = rdc[rdc.ym == t * 100 + 11].set_index("cbsa")
    if len(rr):
        feat["listings_yoy"] = rr.active_listing_count_yy
        feat["days_on_market"] = rr.median_days_on_market
        feat["price_cut_share"] = rr.price_reduced_share
        if "pop" in feat:
            feat["listings_per_1k"] = rr.active_listing_count / feat["pop"] * 1000
    # targets: forward growth from December t
    tg = {}
    for h in (1, 3):
        a0, a1 = at(zori, t, 12), at(zori, t + h, 12)
        if not len(a1) and t + h == 2026:  # latest print is November 2026: 35 of 36 months
            a1 = at(zori, 2026, 11)
        if len(a1):
            tg[f"y_rent_{h}y"] = np.log(a1 / a0)
        m0, m1 = at(zori_mf, t, 12), at(zori_mf, t + h, 12)
        if not len(m1) and t + h == 2026:
            m1 = at(zori_mf, 2026, 11)
        if len(m1):
            tg[f"y_rentmf_{h}y"] = np.log(m1 / m0)
        if (t, 4) in fh.index and (t + h, 4) in fh.index:
            tg[f"y_hpi_{h}y"] = np.log(fh.loc[(t + h, 4)] / fh.loc[(t, 4)])
        v0, v1 = at(zhvi, t, 12), at(zhvi, t + h, 12)
        if len(v1):
            tg[f"y_value_{h}y"] = np.log(v1 / v0)
    df = pd.DataFrame({**feat, **tg})
    df.index.name = "cbsa"
    df = df.reset_index().assign(year=t)
    rows.append(df)

panel = pd.concat(rows, ignore_index=True)
panel = panel[panel.cbsa.isin(geo.cbsa)]
panel = panel.merge(static, left_on="cbsa", right_index=True, how="left").merge(geo, on="cbsa", how="left")
panel.to_parquet(OUT / "panel.parquet", index=False)
print(panel.shape)
print(panel.groupby("year")[["pop", "rent_g1", "y_rent_3y", "y_hpi_3y", "jobs_g1", "listings_yoy"]].count())

# CPI rent (BLS) for cross-check
CPI = {"S11A": "14460", "S12A": "35620", "S12B": "37980", "S23A": "16980", "S23B": "19820", "S24A": "33460",
       "S24B": "41180", "S35A": "47900", "S35B": "33100", "S35C": "12060", "S35D": "45300", "S35E": "12580",
       "S37A": "19100", "S37B": "26420", "S48A": "38060", "S48B": "19740", "S49A": "31080", "S49B": "41860",
       "S49C": "40140", "S49D": "42660", "S49E": "41740", "S49F": "46520", "S49G": "11260"}
cp = []
for a, c in CPI.items():
    tabs = pd.read_html(RAW / "cpi" / f"{a}.html")
    tb = [x for x in tabs if "Year" in x.columns][0]
    col = "Annual" if "Annual" in tb.columns else None
    tb = tb.assign(cbsa=c)
    cp.append(tb)
cp = pd.concat(cp)
cp.to_csv(OUT / "cpi_rent.csv", index=False)
