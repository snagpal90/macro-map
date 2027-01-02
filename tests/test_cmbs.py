from datetime import date

import pandas as pd

from pipeline.loaders.sec_cmbs import CMBS_NAME, NOT_CMBS, issuer, loan_file, parse_assets, property_rows, rollup

XML = b"""<?xml version="1.0"?>
<assetData xmlns="http://www.sec.gov/edgar/document/absee/cmbs/assetdata">
 <assets>
  <assetTypeNumber>Prospectus Loan ID</assetTypeNumber><assetNumber>1</assetNumber>
  <reportingPeriodEndDate>10-31-2026</reportingPeriodEndDate>
  <maturityDate>06-01-2027</maturityDate>
  <reportPeriodEndActualBalanceAmount>100000000.00</reportPeriodEndActualBalanceAmount>
  <paymentStatusLoanCode>3</paymentStatusLoanCode>
  <originatorName>Big Lender</originatorName><primaryServicerName>Servicer Co</primaryServicerName>
  <mostRecentSpecialServicerTransferDate>2026-08-01</mostRecentSpecialServicerTransferDate>
  <mostRecentMasterServicerReturnDate>2024-01-01</mostRecentMasterServicerReturnDate><workoutStrategyCode>5</workoutStrategyCode>
  <property><propertyName>One Tower</propertyName><propertyAddress>1 Main St</propertyAddress><propertyCity>New York</propertyCity><propertyState>NY</propertyState>
   <propertyCounty>New York</propertyCounty><propertyZip>10001</propertyZip><propertyTypeCode>OF</propertyTypeCode>
   <mostRecentValuationAmount>125000000</mostRecentValuationAmount>
   <mostRecentFinancialsStartDate>2026-01-01</mostRecentFinancialsStartDate><mostRecentFinancialsEndDate>2026-06-30</mostRecentFinancialsEndDate>
   <mostRecentNetOperatingIncomeAmount>2975000</mostRecentNetOperatingIncomeAmount>
   <mostRecentDebtServiceCoverageNetOperatingIncomePercentage>0.85</mostRecentDebtServiceCoverageNetOperatingIncomePercentage></property>
 </assets>
 <assets>
  <assetNumber>2</assetNumber><reportingPeriodEndDate>2026-10-31</reportingPeriodEndDate><maturityDate>2031-01-01</maturityDate>
  <reportPeriodEndActualBalanceAmount>50000000</reportPeriodEndActualBalanceAmount><paymentStatusLoanCode>0</paymentStatusLoanCode>
  <mostRecentDebtServiceCoverageNetOperatingIncomePercentage>1.9</mostRecentDebtServiceCoverageNetOperatingIncomePercentage>
  <property><propertyName>A</propertyName><propertyState>NY</propertyState><propertyCounty>Kings</propertyCounty><propertyTypeCode>MF</propertyTypeCode>
   <mostRecentNetOperatingIncomeAmount>4500000</mostRecentNetOperatingIncomeAmount></property>
  <property><propertyName>B</propertyName><mostRecentNetOperatingIncomeAmount>4500000</mostRecentNetOperatingIncomeAmount><propertyState>NY</propertyState><propertyCounty>Kings</propertyCounty><propertyTypeCode>MF</propertyTypeCode></property>
 </assets>
</assetData>"""


def test_parse_and_rollup():
    loans = parse_assets(XML)
    assert len(loans) == 2 and len(loans[1]["_props"]) == 2
    props = property_rows(loans, "123")
    assert len(props) == 3 and props["balance"].tolist() == [100e6, 25e6, 25e6]
    assert props["report_end"].iloc[0] == date(2026, 10, 31)
    one = props.iloc[0]
    assert one.dscr == 0.85                                                   # property-level DSCR
    assert abs(one.noi - 2975000 * 365 / 181) < 1 and abs(one.debt_yield - 0.06) < 1e-4   # half-year NOI annualized
    assert one.ss_since == date(2026, 8, 1) and one.workout == "5" and one.servicer == "Servicer Co" and one.value == 125e6
    assert props.iloc[1].dscr == 1.9 and abs(props.iloc[1].debt_yield - 0.18) < 1e-9       # loan-level DSCR fallback; 9M / 50M
    assert props.iloc[1].ss_since is None
    props["geo_id"] = ["county:36061", "county:36047", "county:36047"]
    members = {"county:36061": ["cbsa:35620", "state:36", "nation:US"], "county:36047": ["cbsa:35620", "state:36", "nation:US"]}
    obs = rollup(props, date(2026, 12, 1), date(2026, 12, 6), members)
    v = obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("cmbs_balance_usd", "cbsa:35620")] == 150e6
    assert ("cmbs_dq_pct", "county:36061") not in v.index            # fewer than 3 loans... only 1 loan
    assert v[("cmbs_balance_usd", "county:36061")] == 100e6


def test_rollup_ratios():
    rows = []
    for i, (st, bal, mat, dy) in enumerate([("3", 100, date(2027, 3, 1), 0.05), ("0", 300, date(2032, 1, 1), 0.10), ("B", 100, date(2030, 1, 1), None)]):
        rows.append({"asset_number": str(i), "geo_id": "county:1", "balance": bal, "status": st, "maturity": mat, "dscr": 1.0 + i, "debt_yield": dy})
    obs = rollup(pd.DataFrame(rows), date(2026, 12, 1), date(2026, 12, 6), {"county:1": ["nation:US"]})
    v = obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("cmbs_dq_pct", "county:1")] == 20.0
    assert v[("cmbs_late_pct", "county:1")] == 40.0
    assert v[("cmbs_maturing_12m_pct", "nation:US")] == 20.0
    assert v[("cmbs_dscr", "county:1")] == round((100 * 1 + 300 * 2 + 100 * 3) / 500, 2)
    assert v[("cmbs_dscr_below_115_pct", "county:1")] == 20.0                  # DSCR 1.0 on 100 of 500
    assert v[("cmbs_debt_yield_pct", "county:1")] == round(100 * (100 * 0.05 + 300 * 0.10) / 400, 2)
    assert v[("cmbs_refi_gap_pct", "county:1")] == 20.0                        # matures Mar 2027 at 5%


def test_names():
    for n in ["BANK 2019-BNK20", "Benchmark 2020-B16 Mortgage Trust", "Wells Fargo Commercial Mortgage Trust 2017-C38",
              "Morgan Stanley Capital I Trust 2017-H1", "BBCMS Mortgage Trust 2022-C14"]:
        assert CMBS_NAME.search(n) and not NOT_CMBS.search(n), n
    assert NOT_CMBS.search("Ford Credit Auto Owner Trust 2024-A")


def test_store(conn):
    from pipeline import registry
    from pipeline.loaders.base import Context
    from pipeline.loaders.sec_cmbs import SecCmbsLoader
    props = property_rows(parse_assets(XML), "123")
    props["accession"], props["company"], props["filed"] = "0001-26-000001", "BANK 2026-BNK1", "2026-11-20"
    ld = SecCmbsLoader(registry.load().metrics_for("sec_cmbs"), context=Context(conn))
    book = ld.store_and_read(props.astype(str).replace({"None": None, "nan": None, "NaT": None}))
    assert len(book) == 3 and book["balance"].sum() == 150e6
    book2 = ld.store_and_read(pd.DataFrame())
    assert len(book2) == 3


def test_loan_list(conn):
    from pipeline import db, registry
    from pipeline.loaders.base import Context
    from pipeline.loaders.sec_cmbs import SecCmbsLoader
    db.upsert_geographies(conn, pd.DataFrame([("county:36061", "county", "36061", "New York County, New York", "36"),
                                              ("county:36047", "county", "36047", "Kings County, New York", "36")],
                                             columns=db.GEO_COLUMNS))
    with conn.cursor() as cur:
        cur.execute("""insert into core.geography (geo_id, level, code, name) values ('cbsa:35620', 'cbsa', '35620', 'New York metro')
                       on conflict do nothing""")
        cur.execute("""insert into core.geo_crosswalk (from_geo, to_geo, weight, method) values
                       ('county:36061', 'cbsa:35620', 1, 'membership'), ('county:36047', 'cbsa:35620', 1, 'membership')""")
    props = property_rows(parse_assets(XML), "123")
    props["accession"], props["company"], props["filed"] = "0001-26-000001", "BANK 2026-BNK1", "2026-11-20"
    ld = SecCmbsLoader(registry.load().metrics_for("sec_cmbs"), context=Context(conn))
    book = ld.store_and_read(props.astype(str).replace({"None": None, "nan": None, "NaT": None}))
    book["geo_id"] = ["county:36061", "county:36047", "county:36047"]
    ld.store_places(book)

    def q(*args):
        with conn.cursor() as cur:
            cur.execute("select public.mm_cmbs_loans(%s::text, %s::text, %s::int, %s::real, %s::text)", args)
            return cur.fetchone()[0]

    r = q(None, None, None, None, None)
    assert r["summary"]["properties"] == 3 and r["summary"]["loans"] == 2 and r["rows"][0]["deal"] == "BANK 2026-BNK1"
    assert q("cbsa:35620", None, None, None, None)["summary"]["balance"] == 150e6
    assert q("county:36047", None, None, None, None)["summary"]["properties"] == 2
    assert q("state:36", "OF", None, None, None)["rows"][0]["property_name"] == "One Tower"
    assert q("state:36", None, None, None, None)["by_type"][0]["ptype"] == "OF"
    assert q(None, None, None, 1.0, None)["summary"]["properties"] == 1          # DSCR 0.85 only
    assert q(None, None, None, None, "dq")["summary"]["dq"] == 100e6
    assert q(None, None, 1200, None, None)["summary"]["properties"] == 3

    def qn(**kw):
        with conn.cursor() as cur:
            casts = {"p_max_dy": "real", "p_special": "boolean"}
            cur.execute("select public.mm_cmbs_loans(" + ", ".join(f"{k} => %({k})s::{casts[k]}" for k in kw) + ")", kw)
            return cur.fetchone()[0]
    assert qn(p_max_dy=0.08)["summary"]["properties"] == 1                       # One Tower at 6%
    sp = qn(p_special=True)
    assert sp["summary"]["special"] == 100e6 and sp["rows"][0]["servicer"] == "Servicer Co" and sp["rows"][0]["address"] == "1 Main St"
    allr = qn()["summary"]
    top = qn()["rows"][0]
    assert abs(top["ltv"] - 0.8) < 1e-6 and top["split"] is not True                    # 100M on a 125M value
    assert allr["refi_gap"] == 100e6 and allr["dscr_below_115"] == 100e6 and abs(allr["debt_yield"] - (100 * 0.06 + 50 * 0.18) / 150) < 1e-3


def test_place_by_zip(conn):
    from pipeline import db, registry
    from pipeline.loaders.base import Context
    from pipeline.loaders.sec_cmbs import SecCmbsLoader
    db.upsert_geographies(conn, pd.DataFrame([("county:36061", "county", "36061", "New York County, New York", "36"),
                                              ("county:36047", "county", "36047", "Kings County, New York", "36")],
                                             columns=db.GEO_COLUMNS))
    with conn.cursor() as cur:
        cur.execute("insert into core.zip_county (zip, geo_id) values ('10001', 'county:36061'), ('11201', 'county:36047')")
    ld = SecCmbsLoader(registry.load().metrics_for("sec_cmbs"), context=Context(conn))
    book = pd.DataFrame({"zip": ["11201", "99999", None, "10001"], "state": ["NY", "NY", "NY", "NJ"],
                         "county": ["New York", "Kings", "Atlantis", None]})
    gid, via_zip = ld.place(book)
    assert gid.tolist() == ["county:36047", "county:36047", None, "county:36061"]   # ZIP beats a wrong county name
    assert via_zip.tolist() == [True, False, False, True]


def _filing(xml, name="d123_asset-data.xml"):
    """A filing's full text as EDGAR serves it, with an oddly named loan file after the cover page."""
    return (b"<SEC-DOCUMENT>0001.txt\n<SEC-HEADER>x</SEC-HEADER>\n<DOCUMENT>\n<TYPE>ABS-EE\n<TEXT>\n<html>cover</html>\n"
            b"</TEXT>\n</DOCUMENT>\n<DOCUMENT>\n<TYPE>EX-102\n<SEQUENCE>2\n<FILENAME>" + name.encode() +
            b"\n<TEXT>\n<XML>\n" + xml + b"\n</XML>\n</TEXT>\n</DOCUMENT>\n</SEC-DOCUMENT>")


def test_loan_file_is_found_by_type():
    assert loan_file(_filing(XML)) == XML.strip()
    assert loan_file(_filing(XML).replace(b"<XML>\n", b"").replace(b"\n</XML>", b"")) == XML.strip()
    assert loan_file(b"<DOCUMENT>\n<TYPE>ABS-EE\n<TEXT>x</TEXT>\n</DOCUMENT>") is None


def test_issuer_is_the_trust_not_the_depositor():
    dep, trust = ("1", "Wells Fargo Commercial Mortgage Securities Inc"), ("2", "BANK 2019-BNK20")
    assert issuer([dep, trust]) == trust == issuer([trust, dep])
    assert issuer([dep]) == dep


def test_fetch_rereads_old_filings_and_reports_skips(conn, monkeypatch):
    """A book read before the DSCR and NOI fields existed is read again, and skipped filings say why."""
    from pipeline import registry
    from pipeline.loaders import sec_cmbs as S
    from pipeline.loaders.base import Context
    today = date.today()
    filed = today
    while filed.weekday() > 4:
        filed -= pd.Timedelta(days=1).to_pytimedelta()
    with conn.cursor() as cur:   # what the first reader left: the deal's rows under the depositor's CIK, no DSCR
        cur.execute("insert into core.cmbs_filing (accession, trust_cik, company, filed) values ('A-1', '1', 'Dep', %s)", (filed,))
        cur.execute("insert into core.cmbs_loan (trust_cik, asset_number, balance) values ('1', '1', 100000000)")
    line = "{:<12}{:<62}{:<12}{:<12}{}\n".format
    index = "".join(line("ABS-EE", n, c, f"{filed:%Y%m%d}", f"edgar/data/{c}/{a}.txt") for n, c, a in [
        ("Wells Fargo Commercial Mortgage Securities Inc", "1", "A-1"), ("BANK 2019-BNK20", "2", "A-1"),
        ("Sequoia Mortgage Trust 2020-1", "3", "A-2"), ("Benchmark 2020-B16 Mortgage Trust", "4", "A-3"),
        ("Ford Credit Auto Owner Trust 2024-A", "5", "A-4")])
    pages = {"A-1": _filing(XML), "A-2": _filing(XML.replace(b"absee/cmbs", b"absee/rmbs"))}
    asked = []

    class R:
        def __init__(self, code, content=b""):
            self.status_code, self.ok, self.content, self.text = code, code == 200, content, content.decode()

    def sec(self, url):
        if "daily-index" in url:
            return R(200, index.encode()) if f"{filed:%Y%m%d}" in url else R(404)
        acc = url.rsplit("/", 1)[-1][:-4]
        asked.append(acc)
        return R(200, pages[acc]) if acc in pages else R(403)

    monkeypatch.setenv("SEC_USER_AGENT", "test t@example.com")
    monkeypatch.setattr(S.SecCmbsLoader, "sec", sec)
    metrics = registry.load().metrics_for("sec_cmbs")
    ld = S.SecCmbsLoader(metrics, context=Context(conn))
    raw = ld.fetch()[0]
    assert sorted(asked) == ["A-1", "A-2", "A-3"]                              # each filing once, no auto loans
    assert ld.failures == ["1 filings skipped, SEC answered 403 (e.g. Benchmark 2020-B16 Mortgage Trust A-3)"]
    book = ld.store_and_read(pd.read_csv(__import__("io").BytesIO(raw.data), dtype=str))
    assert set(book["trust_cik"]) == {"2"} and len(book) == 3                  # depositor copy gone, not counted twice
    assert book["dscr"].notna().any() and book["debt_yield"].notna().all()
    assert "A-1" in ld.seen()                                                  # and it is not read a third time


def test_split_loans():
    """A 100M note of a 500M loan: NOI, debt service and value are for the whole property, balance and payment for the note."""
    from pipeline.loaders.sec_cmbs import DSCR_SEC_TAG, DSCR_TAG, debt_yield, loan_terms, loan_to_value

    def check(ln, props, bal=100e6):
        t = loan_terms(ln, props, bal)
        dy, ltv = debt_yield(props, bal, t), loan_to_value(ln, props, bal, t)
        return dy and round(dy, 3), ltv and round(ltv, 3), t.split

    uw = {"netoperatingincomesecuritizationamount": "37500000", DSCR_SEC_TAG: "1.5"}     # 25M a year on the whole loan
    prop = {"mostrecentnetoperatingincomeamount": "35000000", "mostrecentdebtserviceamount": "25000000",
            "valuationsecuritizationamount": "800000000"}
    ln = {"totalscheduledprincipalinterestdueamount": "416666.67",                       # 5M a year on 100M
          "periodicprincipalandinterestpaymentsecuritizationamount": "416666.67",
          "scheduledprincipalbalancesecuritizationamount": "100000000"}
    whole = (0.07, 0.625, True)                                                          # not 35% and 12.5%
    assert check(ln, [{**prop, **uw}]) == whole
    assert check(ln, [prop]) == whole                                                    # latest statement only
    assert check(ln, [{**prop, "mostrecentdebtserviceamount": "", DSCR_TAG: "1.4"}]) == whole    # worked back from coverage
    assert check(ln, [{**uw, "valuationsecuritizationamount": "800000000"}]) == (None, 0.625, True)    # underwriting only
    # maturity month: the balloon is ignored and the payment at securitization used
    assert check({**ln, "totalscheduledprincipalinterestdueamount": "100416666"}, [prop]) == whole
    # clearly a slice, share unknown: blank, not wrong
    assert check({}, [prop]) == (None, None, True)

    # the note is the whole loan
    own = {"mostrecentnetoperatingincomeamount": "7000000", "mostrecentdebtserviceamount": "5000000", "valuationsecuritizationamount": "160000000"}
    own_uw = {"netoperatingincomesecuritizationamount": "7500000", DSCR_SEC_TAG: "1.5"}
    assert check(ln, [own]) == check(ln, [{**own, **own_uw}]) == (0.07, 0.625, False)
    # two properties: LTV is the loan over both values, and blank when one is missing
    two = [{**own, "mostrecentdebtserviceamount": "2500000", "valuationsecuritizationamount": v} for v in ("60000000", "100000000")]
    assert check(ln, two)[1:] == (0.625, False)
    assert check(ln, [own, {}]) == (None, None, None)
    assert loan_to_value(ln, [{"mostrecentvaluationamount": "1"}], 100e6, loan_terms(ln, [own], 100e6)) is None    # a reporting error


def test_part_year_statements():
    """Half-year dates over figures that are either half-year or already annualized: neither may invent a slice."""
    from pipeline.loaders.sec_cmbs import DSCR_SEC_TAG, debt_yield, loan_terms, loan_to_value, yearly_noi
    half = {"mostrecentfinancialsstartdate": "2026-01-01", "mostrecentfinancialsenddate": "2026-06-30", "valuationsecuritizationamount": "160000000"}
    uw = {"netoperatingincomesecuritizationamount": "7500000", DSCR_SEC_TAG: "1.5"}
    ln = {"totalscheduledprincipalinterestdueamount": "416666.67", "periodicprincipalandinterestpaymentsecuritizationamount": "416666.67",
          "scheduledprincipalbalancesecuritizationamount": "100000000"}
    yearly = {**half, "mostrecentnetoperatingincomeamount": "7000000", "mostrecentdebtserviceamount": "5000000"}
    six = {**half, "mostrecentnetoperatingincomeamount": "3471233", "mostrecentdebtserviceamount": "2479452"}
    for p in ({**yearly, **uw}, {**six, **uw}, yearly, six):
        t = loan_terms(ln, [p], 100e6)
        assert t.split is False and round(yearly_noi(p, t), -5) == 7e6
        assert round(debt_yield([p], 100e6, t), 3) == 0.07 and round(loan_to_value(ln, [p], 100e6, t), 3) == 0.625

    # payments fell with rates since the statement: the two measures disagree, so no LTV; debt yield needs no share
    fell = {**ln, "totalscheduledprincipalinterestdueamount": "250000"}
    p = {**uw, "mostrecentnetoperatingincomeamount": "7000000", "mostrecentdebtserviceamount": "5000000", "valuationsecuritizationamount": "160000000"}
    t = loan_terms(fell, [p], 100e6)
    assert t.share is None and t.split is None and loan_to_value(fell, [p], 100e6, t) is None

    # sized as a fifth of the loan, but then the whole loan was 312% of value when issued: the value is this note's own
    p = {"mostrecentnetoperatingincomeamount": "35000000", "mostrecentdebtserviceamount": "25000000", "valuationsecuritizationamount": "160000000"}
    t = loan_terms(ln, [p], 100e6)
    assert t.split is True and loan_to_value(ln, [p], 100e6, t) is None and round(debt_yield([p], 100e6, t), 3) == 0.07
