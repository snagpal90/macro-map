"""CMBS loan performance from SEC Form ABS-EE (free, monthly, every public CMBS deal since late 2016).

Each public CMBS trust files an ABS-EE every month with an XML "asset data file" (exhibit EX-102): one record per
loan with its properties (name, city, state, county, ZIP, property type), current balance, maturity date, payment
status, DSCR, occupancy and NOI. Private 144A deals (most single-borrower deals, all CRE CLOs) and deals issued before
2016 are not included.

How this loader works:
  1. read EDGAR's daily form indexes since the last run and pick ABS-EE filings by CMBS-looking trust names
  2. download each filing, take its EX-102 loan file, keep each trust's newest report in core.cmbs_loan (one row per
     property). Filings that give no loans are counted by reason in the run log
  3. roll the current book up by county, metro, state and nation, by the first day of the run month:
       cmbs_balance_usd        outstanding balance
       cmbs_dq_pct             share of balance 30+ days delinquent or in non-performing maturity default
       cmbs_late_pct           ... including loans late but under 30 days and matured balloons still performing
       cmbs_maturing_12m_pct   share of balance maturing in the next 12 months (the refinancing wall)
       cmbs_dscr               balance-weighted DSCR (NOI basis), loans reporting one between 0 and 10
       cmbs_dscr_below_115_pct share of balance (loans reporting DSCR) under 1.15x
       cmbs_debt_yield_pct     balance-weighted debt yield: annualized most recent NOI / current loan balance
       cmbs_refi_gap_pct       share of balance maturing in 12 months with a debt yield under 8% (hard to refinance)
DSCR, NOI and valuations sit inside each <property> element, not on the loan. Properties are placed in a county by
ZIP (Census ZCTA-to-county file, largest land-area share), falling back to the reported county name.
The tape does not name the borrower or sponsor; it does name the originator and primary servicer, and dates the
latest transfer to special servicing.
SEC asks automated clients to identify themselves with a contact email: set the SEC_USER_AGENT secret, e.g.
"Overlay research you@example.com". Without it the loader does nothing.
"""
from __future__ import annotations

import io
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, timedelta
from math import log
from typing import NamedTuple

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos
from .defense import STATE_FIPS
from .lbnl_queues import norm

DAILY_INDEX = "https://www.sec.gov/Archives/edgar/daily-index/{y}/QTR{q}/form.{d:%Y%m%d}.idx"
ARCHIVE = "https://www.sec.gov/Archives/{path}"
CMBS_NAME = re.compile(r"(commercial mortgage|mortgage trust|mortgage securities trust|capital i trust|"
                       r"^bank5? 20\d\d|^benchmark 20\d\d|^comm 20\d\d|^bbcms|^cd 20\d\d|^csail|^ubs commercial|"
                       r"^msbam|^citigroup commercial|^jpmbb|^jpmcc|^jpmdb|^gs mortgage|^wfrbs|^bmo 20\d\d|^3650r)", re.I)
NOT_CMBS = re.compile(r"(auto|card|lease|equipment|student|receivables|residential|rmbs|home equity)", re.I)
FIRST_LOOKBACK_DAYS = 45      # first run: last ~6 weeks gets every trust's latest monthly report
MAX_FILINGS_PER_RUN = 600
READ_MINUTES = 15             # then stop; the next run carries on from the last filing read
PARSER = 5                    # raise when property_rows keeps new fields, so recent filings are read again
PAUSE = 0.15                  # SEC allows 10 requests a second; stay well under
DQ_CODES = {"1", "2", "3", "5", "6"}        # 30-59, 60-89, 90-119, non-performing matured balloon, 120+
LATE_CODES = DQ_CODES | {"A", "B", "4"}     # plus in grace, under 30 days late, performing matured balloon
ZCTA_COUNTY = "https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_county20_natl.txt"
DSCR_TAG = "mostrecentdebtservicecoveragenetoperatingincomepercentage"
DSCR_SEC_TAG = "debtservicecoveragenetoperatingincomesecuritizationpercentage"
SPLIT_SHARE = 0.85            # this note pays under 85% of the property's reported debt service: it is a slice
AGREE = 1.2                   # two estimates of a slice's share within 20% of each other agree
UW_SPLIT = 0.6                # on underwriting figures alone; an interest-only payment over amortizing debt service is 0.7+
MAX_ISSUE_LTV = 0.85          # deals don't take whole loans above this, so a slice sized that way is sized wrong
MAX_LTV = 5                   # beyond 500% the value or balance is a reporting error
MAX_CONSTANT = 0.15           # yearly payments over 15% of the balance aren't one loan's normal debt service
REFI_DY = 0.08                # debt yield under this at maturity is hard to refinance at today's lending terms
NOT_CMBS_FILE = "not a CMBS loan file"    # residential trusts share the "mortgage trust" name
PTYPE = {"MF": "Multifamily", "RT": "Retail", "OF": "Office", "IN": "Industrial", "LO": "Lodging",
         "MU": "Mixed use", "HC": "Healthcare", "SS": "Self storage", "WH": "Warehouse", "MH": "Manufactured housing",
         "CH": "Cooperative housing", "OT": "Other", "SE": "Securities", "ZZ": "Missing"}


def loan_file(filing: bytes) -> bytes | None:
    """The EX-102 XML inside a filing's full text (SGML). File names differ by filer; the document type doesn't."""
    m = re.search(rb"<TYPE>EX-102[^\r\n]*(.*?)</DOCUMENT>", filing, re.S | re.I)
    body = re.search(rb"<TEXT>(.*?)(?:</TEXT>|$)", m.group(1), re.S | re.I) if m else None
    if not body:
        return None
    wrapped = re.search(rb"<XML>(.*?)</XML>", body.group(1), re.S | re.I)
    return (wrapped or body).group(1).strip()    # an XML declaration must come first


def issuer(listings: list[tuple[str, str]]) -> tuple[str, str]:
    """(cik, company) of the trust. The index can list a filing under its depositor too, whose CIK is shared by many
    deals; deal names carry their year ("BANK 2019-BNK20")."""
    return next((x for x in listings if re.search(r"\b20\d\d\b", x[1])), listings[0])


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_assets(xml: bytes) -> list[dict]:
    """One dict per loan; properties as a list of dicts. Tag names kept as in the file (lower-cased)."""
    loans = []
    for _, el in ET.iterparse(io.BytesIO(xml), events=("end",)):
        if local(el.tag).lower() not in ("assets", "asset"):
            continue
        loan, props = {}, []
        for ch in el:
            t = local(ch.tag).lower()
            if t == "property":
                props.append({local(p.tag).lower(): (p.text or "").strip() for p in ch})
            elif len(ch) == 0:
                loan[t] = (ch.text or "").strip()
        loan["_props"] = props
        loans.append(loan)
        el.clear()
    return loans


def num(v) -> float | None:
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def to_date(v) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        try:
            d = pd.to_datetime(v)
            return None if pd.isna(d) else d.date()
        except Exception:  # noqa: BLE001
            return None


def annualize(p: dict, amount: float | None) -> float | None:
    """An amount from the most recent operating statement as a yearly rate, when that statement covers part of a year."""
    a, b = to_date(p.get("mostrecentfinancialsstartdate")), to_date(p.get("mostrecentfinancialsenddate"))
    if amount is not None and a and b and 60 <= (b - a).days < 330:
        return amount * 365 / ((b - a).days + 1)
    return amount


def total(values: list[float | None]) -> float | None:
    return sum(values) if values and all(v is not None for v in values) else None


def debt_service(ln: dict, props: list[dict], noi_tag: str, dscr_tag: str) -> list[float | None]:
    """Each property's debt service, worked back from its NOI and coverage; it covers the same months as the NOI."""
    parts = []
    for p in props:
        noi, c = num(p.get(noi_tag)), num(p.get(dscr_tag) or ln.get(dscr_tag))
        parts.append(noi / c if noi and c and noi > 0 and c > 0 else None)
    return parts


class Terms(NamedTuple):
    share: float | None      # this deal's share of the whole loan; None when unknown
    split: bool | None       # the loan is split across deals; None when the report can't tell
    annual: bool             # the latest statement's figures are already yearly, even if its dates cover part of a year
    own: float | None        # this note's yearly payments
    whole: float | None      # the property's debt service on the same basis as its reported NOI


def loan_terms(ln: dict, props: list[dict], bal: float) -> Terms:
    """How this deal's note relates to the whole loan.

    Big loans are cut into notes held by several deals. The balance and monthly payment are this deal's note, but the
    property's NOI, debt service and value can be for the whole loan. The note's payments over the property's debt
    service give its share, measured twice: at securitization (underwritten, always a full year) and on the latest
    statement. The latest one alone can mislead: some servicers report part-year statements already annualized, and
    floating-rate payments move. When the two disagree the share is unknown rather than guessed."""
    # the month a loan matures its payment includes the whole balance; use the payment at securitization then
    sec = num(ln.get("periodicprincipalandinterestpaymentsecuritizationamount"))
    own = next((12 * x for x in (num(ln.get("totalscheduledprincipalinterestdueamount")), sec)
                if x and 0.02 < 12 * x / bal < MAX_CONSTANT), None)
    uw_debt = total(debt_service(ln, props, "netoperatingincomesecuritizationamount", DSCR_SEC_TAG))
    uw = 12 * sec / uw_debt if sec and sec > 0 and uw_debt else None

    owed = [num(p.get("mostrecentdebtserviceamount")) for p in props]
    owed = [o if o and o > 0 else None for o in owed]
    if total(owed) is None:
        owed = debt_service(ln, props, "mostrecentnetoperatingincomeamount", DSCR_TAG)
    whole, yearly = total(owed), total([annualize(p, o) for p, o in zip(props, owed)])
    part_year = bool(whole) and yearly > whole * 1.05    # by its dates; the figures may be yearly all the same
    ref = uw_debt or own
    annual = part_year and bool(ref) and abs(log(whole / ref)) < abs(log(yearly / ref))
    now = own / (whole if annual else yearly) if own and whole else None

    def terms(share, split):
        return Terms(share, split, annual, own, whole)

    if now and uw:
        if min(now, uw) >= SPLIT_SHARE:
            return terms(1.0, False)
        if max(now, uw) / min(now, uw) < AGREE:
            return terms(now, True) if now < SPLIT_SHARE else terms(1.0, False)
        return terms(None, True if max(now, uw) < UW_SPLIT else None)
    if now:
        if now >= SPLIT_SHARE:
            return terms(1.0, False)
        return terms(None, None) if part_year else terms(now, True)
    if uw:
        return terms(1.0, False) if uw >= SPLIT_SHARE else terms(uw, True) if uw < UW_SPLIT else terms(None, None)
    if whole:                # the note's payments are missing: does the debt service fit this balance?
        return terms(None, True) if whole / bal > MAX_CONSTANT else terms(1.0, False)
    return terms(None, None)


def yearly_noi(p: dict, t: Terms) -> float | None:
    noi = num(p.get("mostrecentnetoperatingincomeamount"))
    return noi if t.annual else annualize(p, noi)


def debt_yield(props: list[dict], bal: float, t: Terms) -> float | None:
    """The note's share of the property's yearly NOI over the note's balance.

    Unless the note is known to be the whole loan, this is coverage times the note's own payments: NOI and debt service
    come from the same statement, so whichever months and whichever part of the loan they are for cancels out."""
    raw = total([num(p.get("mostrecentnetoperatingincomeamount")) for p in props])
    if raw is None:
        return None              # a property's income is missing: the total would be too low
    if t.split is False:
        dy = total([yearly_noi(p, t) for p in props]) / bal
    elif t.whole and t.own:
        dy = raw / t.whole * t.own / bal
    elif t.share:
        dy = total([yearly_noi(p, t) for p in props]) * t.share / bal
    else:
        return None
    return dy if -0.5 < dy < 1 else None


def latest_value(p: dict) -> float | None:
    v = num(p.get("mostrecentvaluationamount")) or num(p.get("valuationsecuritizationamount"))
    return v if v and v > 0 else None


def issue_ltv(ln: dict, props: list[dict], share: float | None) -> float | None:
    """LTV of the whole loan when the deal was issued."""
    first = num(ln.get("scheduledprincipalbalancesecuritizationamount")) or num(ln.get("originalloanamount"))
    value = total([num(p.get("valuationsecuritizationamount")) or None for p in props])
    return first / share / value if first and value and share else None


def loan_to_value(ln: dict, props: list[dict], bal: float, t: Terms) -> float | None:
    """The whole loan (the note grossed up by its share) over the value of all its properties."""
    value = total([latest_value(p) for p in props])
    if t.share is None or value is None:
        return None
    if t.split and (issue_ltv(ln, props, t.share) or 0) > MAX_ISSUE_LTV:
        return None              # nobody lent that much: the share is wrong, or the value is for this note only
    ltv = bal / t.share / value
    return ltv if ltv < MAX_LTV else None


def property_rows(loans: list[dict], trust_cik: str) -> pd.DataFrame:
    rows = []
    for ln in loans:
        bal = num(ln.get("reportperiodendactualbalanceamount")) or num(ln.get("reportperiodendscheduledloanbalanceamount"))
        if not bal or bal <= 0:
            continue
        props = ln["_props"] or [{}]
        share = bal / len(props)
        terms = loan_terms(ln, props, bal)
        nois = [yearly_noi(p, terms) for p in props]
        dy, ltv, first = debt_yield(props, bal, terms), loan_to_value(ln, props, bal, terms), issue_ltv(ln, props, terms.share)
        ss_in, ss_out = to_date(ln.get("mostrecentspecialservicertransferdate")), to_date(ln.get("mostrecentmasterservicerreturndate"))
        for p, noi in zip(props, nois):
            dscr = num(p.get(DSCR_TAG) or ln.get(DSCR_TAG))
            rows.append({
                "trust_cik": trust_cik, "asset_number": ln.get("assetnumber"),
                "report_end": to_date(ln.get("reportingperiodenddate")),
                "property_name": (p.get("propertyname") or "")[:200], "city": p.get("propertycity"),
                "state": (p.get("propertystate") or "").upper()[:2], "zip": (p.get("propertyzip") or "")[:5],
                "county": p.get("propertycounty"), "ptype": p.get("propertytypecode") or "ZZ",
                "balance": round(share, 2), "maturity": to_date(ln.get("maturitydate")),
                "status": (ln.get("paymentstatusloancode") or "").strip().upper(),
                "dscr": dscr if dscr is not None and 0 < dscr < 10 else None,
                "occupancy": num(p.get("mostrecentphysicaloccupancypercentage") or ln.get("mostrecentphysicaloccupancypercentage")),
                "modified": (ln.get("modifiedindicator") or "").lower() == "true",
                "address": (p.get("propertyaddress") or "")[:200] or None,
                "units": num(p.get("unitsbedsroomsnumber")), "sqft": num(p.get("netrentablesquarefeetnumber")),
                "noi": round(noi, 2) if noi is not None else None,
                "value": latest_value(p),
                "debt_yield": round(dy, 4) if dy is not None else None, "split": terms.split,
                "ltv": round(ltv, 4) if ltv is not None else None,
                "issue_ltv": round(first, 4) if first is not None else None,
                "originator": (ln.get("originatorname") or "")[:120] or None,
                "servicer": (ln.get("primaryservicername") or "")[:120] or None,
                "ss_since": ss_in if ss_in and (ss_out is None or ss_out < ss_in) else None,
                "workout": (ln.get("workoutstrategycode") or "").strip() or None,
            })
    return pd.DataFrame(rows)


def rollup(props: pd.DataFrame, period: date, today: date, members: dict[str, list[str]]) -> pd.DataFrame:
    """props needs geo_id (county) plus balance/status/maturity/dscr. members: county geo_id -> [cbsa, state, nation]."""
    p = props.dropna(subset=["geo_id"]).copy()
    p["dq"] = p["status"].isin(DQ_CODES)
    p["late"] = p["status"].isin(LATE_CODES)
    horizon = today + timedelta(days=365)
    p["mat12"] = p["maturity"].map(lambda d: d is not None and d <= horizon)
    long = []
    for gid, sub in p.groupby("geo_id"):
        for g in [gid] + members.get(gid, []):
            long.append(sub.assign(agg=g))
    if not long:
        return pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"])
    x = pd.concat(long, ignore_index=True)
    x["bal_dq"] = x["balance"] * x["dq"]
    x["bal_late"] = x["balance"] * x["late"]
    x["bal_mat"] = x["balance"] * x["mat12"]
    x["dscr_w"] = x["balance"] * x["dscr"]
    x["bal_dscr"] = x["balance"] * x["dscr"].notna()
    dy = pd.to_numeric(x["debt_yield"], errors="coerce") if "debt_yield" in x else pd.Series(float("nan"), index=x.index)
    x["bal_weak"] = x["balance"] * (x["dscr"] < 1.15)
    x["dy_w"] = (x["balance"] * dy).fillna(0)
    x["bal_dy"] = x["balance"] * dy.notna()
    x["bal_gap"] = x["balance"] * (x["mat12"] & (dy < REFI_DY))
    g = x.groupby("agg").agg(bal=("balance", "sum"), dq=("bal_dq", "sum"), late=("bal_late", "sum"),
                             mat=("bal_mat", "sum"), dw=("dscr_w", "sum"), bd=("bal_dscr", "sum"),
                             weak=("bal_weak", "sum"), yw=("dy_w", "sum"), by=("bal_dy", "sum"), gap=("bal_gap", "sum"),
                             loans=("asset_number", "nunique"))
    out = {
        "cmbs_balance_usd": g["bal"].round(0),
        "cmbs_dq_pct": (100 * g["dq"] / g["bal"]).round(2),
        "cmbs_late_pct": (100 * g["late"] / g["bal"]).round(2),
        "cmbs_maturing_12m_pct": (100 * g["mat"] / g["bal"]).round(2),
        "cmbs_dscr": (g["dw"] / g["bd"]).where(g["bd"] > 0).round(2),
        "cmbs_dscr_below_115_pct": (100 * g["weak"] / g["bd"]).where(g["bd"] > 0).round(2),
        "cmbs_debt_yield_pct": (100 * g["yw"] / g["by"]).where(g["by"] > 0).round(2),
        "cmbs_refi_gap_pct": (100 * g["gap"] / g["bal"]).where(g["by"] > 0).round(2),
    }
    frames = []
    for mid, s in out.items():
        s = s[g["loans"] >= (1 if mid == "cmbs_balance_usd" else 3)].dropna()   # ratios need 3+ loans
        frames.append(pd.DataFrame({"metric_id": mid, "geo_id": s.index, "period": period, "value": s.values, "moe": None}))
    return pd.concat(frames, ignore_index=True)


class SecCmbsLoader(Loader):
    source_id = "sec_cmbs"
    http_retries = 0   # sec() paces and repeats its own calls

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        ua = os.environ.get("SEC_USER_AGENT", "").strip()
        self.ua = {"User-Agent": ua, "Accept-Encoding": "gzip, deflate"} if "@" in ua else None

    def sec(self, url: str):
        time.sleep(PAUSE)
        for attempt in range(3):
            r = self.http.get(url, headers=self.ua, timeout=120)
            if r.status_code in (429, 503):
                time.sleep(5 * (attempt + 1))
                continue
            return r
        return r

    def seen(self) -> set[str]:
        if not self.ctx:
            return set()
        with self.ctx.conn.cursor() as cur:
            cur.execute("select accession from core.cmbs_filing where parser >= %s", (PARSER,))
            return {a for (a,) in cur.fetchall()}

    def candidates(self) -> list[dict]:
        """CMBS-looking ABS-EE filings in recent daily indexes, oldest first, one entry per filing."""
        last = None
        if self.ctx:
            with self.ctx.conn.cursor() as cur:
                cur.execute("select max(filed) from core.cmbs_filing where parser >= %s", (PARSER,))
                last = cur.fetchone()[0]
        d = (last - timedelta(days=3)) if last else date.today() - timedelta(days=FIRST_LOOKBACK_DAYS)
        found: dict[str, dict] = {}
        while d <= date.today():
            if d.weekday() < 5:
                r = self.sec(DAILY_INDEX.format(y=d.year, q=(d.month - 1) // 3 + 1, d=d))
                if r.ok:
                    for line in r.text.splitlines():
                        m = re.match(r"^(ABS-EE(?:/A)?)\s+(.+?)\s{2,}(\d+)\s+(\d{8})\s+(\S+)", line)
                        if not m:
                            continue
                        company, cik, filed, path = m.group(2).strip(), m.group(3), m.group(4), m.group(5)
                        acc = path.rsplit("/", 1)[-1].replace(".txt", "")
                        f = found.setdefault(acc, {"accession": acc, "path": path, "listings": [],
                                                   "filed": f"{filed[:4]}-{filed[4:6]}-{filed[6:]}"})
                        f["listings"].append((cik, company))
            d += timedelta(days=1)
        out = []
        for f in found.values():
            f["trust_cik"], f["company"] = issuer(f["listings"])
            names = [n for _, n in f["listings"]]
            if any(CMBS_NAME.search(n) for n in names) and not any(NOT_CMBS.search(n) for n in names):
                out.append(f)
        return out

    def read(self, f: dict) -> tuple[pd.DataFrame | None, str | None]:
        """(property rows, None), or (None, why the filing gave none)."""
        r = self.sec(ARCHIVE.format(path=f["path"]))
        if not r.ok:
            return None, f"SEC answered {r.status_code}"
        xml = loan_file(r.content)
        if xml is None:
            return None, "no EX-102 loan file"
        if b"absee/cmbs" not in xml[:3000].lower():
            return None, NOT_CMBS_FILE
        props = property_rows(parse_assets(xml), f["trust_cik"])
        if props.empty:
            return None, "no loans with a balance"
        props["accession"], props["company"], props["filed"] = f["accession"], f["company"], f["filed"]
        props["registrants"] = "|".join(c for c, _ in f["listings"])
        return props, None

    def fetch(self) -> list[RawFile]:
        if not self.ua:
            print("::warning::sec_cmbs: SEC_USER_AGENT secret not set (SEC requires a contact email); skipped")
            return []
        seen = self.seen()
        todo = [f for f in self.candidates() if f["accession"] not in seen][:MAX_FILINGS_PER_RUN]
        print(f"  sec_cmbs: {len(todo)} new CMBS ABS-EE filings to read")
        bundle, skipped, example = [], Counter(), {}
        stop = time.monotonic() + READ_MINUTES * 60
        for i, f in enumerate(todo):
            if time.monotonic() > stop:
                print(f"  sec_cmbs: time is up, {len(todo) - i} filings left for the next run")
                break
            try:
                props, why = self.read(f)
            except Exception as e:  # noqa: BLE001
                props, why = None, f"{type(e).__name__}: {str(e)[:80]}"
            if props is None:
                skipped[why] += 1
                example.setdefault(why, f"{f['company']} {f['accession']}")
            else:
                bundle.append(props)
        print(f"  sec_cmbs: {len(bundle)} filings gave loans")
        if bundle:
            loans = pd.concat([b[["accession", "asset_number", "split", "debt_yield", "ltv", "issue_ltv"]] for b in bundle])
            loans = loans.drop_duplicates(["accession", "asset_number"])
            dy = pd.to_numeric(loans["debt_yield"], errors="coerce").dropna()
            split = loans["split"].map({True: "yes", False: "no"}).fillna("unknown").value_counts()
            print(f"  sec_cmbs: {len(loans)} loans, {split.get('yes', 0)} are slices of loans split across deals, can't tell for "
                  f"{split.get('unknown', 0)}; debt yield for {len(dy)}, quartiles {', '.join(f'{q:.1%}' for q in dy.quantile([.25, .5, .75]))}")
            # sound sizing gives slices about the same LTV at issue as other loans
            for name, g in loans.groupby(loans["split"].map({True: "slices", False: "whole loans"}).fillna("can't tell")):
                a, b, d = (pd.to_numeric(g[c], errors="coerce").dropna() for c in ("issue_ltv", "ltv", "debt_yield"))
                print(f"  sec_cmbs: {name}: {len(g)}, LTV at issue {a.median():.0%} ({(a > MAX_ISSUE_LTV).mean():.0%} over "
                      f"{MAX_ISSUE_LTV:.0%}), LTV now {b.median():.0%} for {len(b)}, debt yield {d.median():.1%} for {len(d)}")
        lines = {why: f"{n} filings skipped, {why} (e.g. {example[why]})" for why, n in skipped.most_common()}
        for line in lines.values():
            print(f"  sec_cmbs: {line}")
        self.failures = [line for why, line in lines.items() if why != NOT_CMBS_FILE]
        if not bundle and not todo and self.ctx:
            # nothing new: still re-roll the book this month if this month's values don't exist yet
            have = self.ctx.existing_periods(["cmbs_balance_usd"])
            if date.today().replace(day=1) in have:
                return []
        df = pd.concat(bundle, ignore_index=True) if bundle else pd.DataFrame()
        data = df.to_csv(index=False).encode() if len(df) else b""
        return [RawFile(dataset=f"{date.today():%Y-%m-%d}", data=data or b"empty", ext="csv",
                        url=f"EDGAR ABS-EE, {len(bundle)} filings")]

    def county_lookup(self) -> dict[tuple[str, str], str]:
        with self.ctx.conn.cursor() as cur:
            cur.execute("select geo_id, name, state_fips from core.geography where level = 'county'")
            return {(st, norm(str(n).split(",")[0])): gid for gid, n, st in cur.fetchall()}

    def zip_lookup(self) -> dict[str, str]:
        """5-digit ZIP -> county geo_id, from core.zip_county (filled from the Census ZCTA file on first use)."""
        with self.ctx.conn.cursor() as cur:
            cur.execute("select zip, geo_id from core.zip_county")
            got = dict(cur.fetchall())
            if got:
                return got
            r = self.http.get(ZCTA_COUNTY, timeout=120)
            r.raise_for_status()
            z = pd.read_csv(io.StringIO(r.content.decode("utf-8-sig")), sep="|", dtype=str)
            z = z.dropna(subset=["GEOID_ZCTA5_20", "GEOID_COUNTY_20"])
            z["land"] = pd.to_numeric(z["AREALAND_PART"], errors="coerce").fillna(0)
            z = z.sort_values("land", ascending=False).drop_duplicates("GEOID_ZCTA5_20")
            with cur.copy("copy core.zip_county (zip, geo_id) from stdin") as cp:
                for zz, c in zip(z["GEOID_ZCTA5_20"], z["GEOID_COUNTY_20"]):
                    cp.write_row([zz, f"county:{c}"])
            return {zz: f"county:{c}" for zz, c in zip(z["GEOID_ZCTA5_20"], z["GEOID_COUNTY_20"])}

    def place(self, book: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
        """County geo_id per property row: by ZIP first, then by state + reported county name."""
        zips, names = self.zip_lookup(), self.county_lookup()
        known = set(names.values())
        by_zip = [zips.get(str(z).zfill(5)[:5]) if isinstance(z, str) and z.strip().isdigit() else None for z in book["zip"]]
        by_zip = [g if g in known else None for g in by_zip]
        by_name = [names.get((STATE_FIPS.get(s or ""), norm(c or ""))) for s, c in zip(book["state"], book["county"])]
        return pd.Series([a or b for a, b in zip(by_zip, by_name)], index=book.index), pd.Series(by_zip, index=book.index).notna()

    def members(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        with self.ctx.conn.cursor() as cur:
            cur.execute("""select from_geo, to_geo from core.geo_crosswalk
                           where method = 'membership' and from_geo like 'county:%' and to_geo like 'cbsa:%'""")
            for f, t in cur.fetchall():
                out.setdefault(f, []).append(t)
            cur.execute("select geo_id, state_fips from core.geography where level = 'county'")
            for gid, st in cur.fetchall():
                out.setdefault(gid, []).extend([f"state:{st}", "nation:US"])
        return out

    def parse(self, raw: RawFile) -> Parsed:
        new = pd.read_csv(io.BytesIO(raw.data), dtype=str) if raw.data != b"empty" else pd.DataFrame()
        today = date.today()
        period = today.replace(day=1)
        obs = pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"])
        notes = {"new_property_rows": int(len(new)), "new_filings": int(new["accession"].nunique()) if len(new) else 0}
        if self.ctx:
            book = self.store_and_read(new)
            book["geo_id"], via_zip = self.place(book)
            self.store_places(book)
            notes["trusts"] = int(book["trust_cik"].nunique())
            notes["placed_in_county_share"] = round(float(book["geo_id"].notna().mean()), 4) if len(book) else 0
            notes["placed_by_zip_share"] = round(float(via_zip.mean()), 4) if len(book) else 0
            notes["unplaced_balance_share"] = round(float(book.loc[book["geo_id"].isna(), "balance"].sum() / max(book["balance"].sum(), 1)), 4)
            if notes["placed_in_county_share"] < 0.9:
                print(f"::warning::sec_cmbs: only {notes['placed_in_county_share']:.0%} of property rows placed in a county")
            notes["by_status"] = book["status"].value_counts().head(12).to_dict()
            obs = rollup(book, period, today, self.members())
            obs = self.keep_declared_levels(obs) if len(obs) else obs
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=50, min_places={"state": 30}, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        p.notes = notes
        return p

    def store_places(self, book: pd.DataFrame) -> None:
        """Write each property row's county (and state) back to core.cmbs_loan for the app's loan list."""
        if not len(book):
            return
        def blank(v):
            return None if v is None or (isinstance(v, float) and pd.isna(v)) or v == "" else v
        pairs = book[["state", "county", "zip", "geo_id"]].drop_duplicates(subset=["state", "county", "zip"])
        with self.ctx.conn.cursor() as cur:
            cur.execute("create temp table cmbs_place (state text, county text, zip text, geo_id text, state_fips text) on commit drop")
            with cur.copy("copy cmbs_place (state, county, zip, geo_id, state_fips) from stdin") as cp:
                for st, co, zp, gid in pairs.itertuples(index=False):
                    st, co, zp = blank(st), blank(co), blank(zp)
                    gid = gid if isinstance(gid, str) else None
                    cp.write_row([st, co, zp, gid, STATE_FIPS.get(st or "")])
            cur.execute("""update core.cmbs_loan l set geo_id = t.geo_id, state_fips = t.state_fips
                           from cmbs_place t
                           where l.state is not distinct from t.state and l.county is not distinct from t.county
                             and l.zip is not distinct from t.zip
                             and (l.geo_id is distinct from t.geo_id or l.state_fips is distinct from t.state_fips)""")
            cur.execute("drop table if exists cmbs_place")

    def store_and_read(self, new: pd.DataFrame) -> pd.DataFrame:
        """Replace each trust's rows with its newest report, then return the whole current book."""
        cols = ["trust_cik", "asset_number", "report_end", "property_name", "city", "state", "zip", "county", "ptype",
                "balance", "maturity", "status", "dscr", "occupancy", "modified",
                "address", "units", "sqft", "noi", "value", "debt_yield", "originator", "servicer", "ss_since", "workout", "split", "ltv"]
        with self.ctx.conn.cursor() as cur:
            if len(new):
                for c in cols:
                    if c not in new:
                        new[c] = None
                for acc, sub in new.groupby("accession"):
                    cik = sub["trust_cik"].iloc[0]
                    rep = sub["report_end"].dropna().max()
                    cur.execute("select max(report_end) from core.cmbs_loan where trust_cik = %s", (cik,))
                    have = cur.fetchone()[0]
                    # rows once stored under the depositor's CIK belong to the trust
                    also = [c for c in str(sub["registrants"].iloc[0]).split("|") if c != cik] if "registrants" in sub else []
                    cur.execute("delete from core.cmbs_loan where trust_cik = any(%s)", (also,))
                    if have is None or (rep and str(rep) >= str(have)):
                        cur.execute("delete from core.cmbs_loan where trust_cik = %s", (cik,))
                        with cur.copy(f"copy core.cmbs_loan ({', '.join(cols)}) from stdin") as cp:
                            for r in sub[cols].itertuples(index=False):
                                cp.write_row([None if (v is None or (isinstance(v, float) and pd.isna(v)) or v == "") else v
                                              for v in r])
                    cur.execute("""insert into core.cmbs_filing (accession, trust_cik, company, filed, report_end, rows, parser)
                                   values (%s, %s, %s, %s, %s, %s, %s) on conflict (accession) do update
                                   set trust_cik = excluded.trust_cik, company = excluded.company, rows = excluded.rows,
                                       report_end = excluded.report_end, parser = excluded.parser, read_at = now()""",
                                (acc, cik, sub["company"].iloc[0], sub["filed"].iloc[0], rep or None, len(sub), PARSER))
            cur.execute(f"select {', '.join(cols)} from core.cmbs_loan")
            book = pd.DataFrame(cur.fetchall(), columns=cols)
        book["balance"] = pd.to_numeric(book["balance"], errors="coerce").fillna(0)
        book["dscr"] = pd.to_numeric(book["dscr"], errors="coerce")
        book["debt_yield"] = pd.to_numeric(book["debt_yield"], errors="coerce")
        book["maturity"] = book["maturity"].map(lambda v: v if isinstance(v, date) else to_date(v) if v else None)
        book["status"] = book["status"].fillna("").astype(str)
        return book
