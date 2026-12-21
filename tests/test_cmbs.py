from datetime import date

import pandas as pd

from pipeline.loaders.sec_cmbs import CMBS_NAME, NOT_CMBS, parse_assets, property_rows, rollup

XML = b"""<?xml version="1.0"?>
<assetData xmlns="http://www.sec.gov/edgar/document/absee/cmbs/assetdata">
 <assets>
  <assetTypeNumber>Prospectus Loan ID</assetTypeNumber><assetNumber>1</assetNumber>
  <reportingPeriodEndDate>10-31-2026</reportingPeriodEndDate>
  <maturityDate>06-01-2027</maturityDate>
  <reportPeriodEndActualBalanceAmount>100000000.00</reportPeriodEndActualBalanceAmount>
  <paymentStatusLoanCode>3</paymentStatusLoanCode>
  <mostRecentDebtServiceCoverageNetOperatingIncomePercentage>0.85</mostRecentDebtServiceCoverageNetOperatingIncomePercentage>
  <property><propertyName>One Tower</propertyName><propertyCity>New York</propertyCity><propertyState>NY</propertyState>
   <propertyCounty>New York</propertyCounty><propertyZip>10001</propertyZip><propertyTypeCode>OF</propertyTypeCode></property>
 </assets>
 <assets>
  <assetNumber>2</assetNumber><reportingPeriodEndDate>2026-10-31</reportingPeriodEndDate><maturityDate>2031-01-01</maturityDate>
  <reportPeriodEndActualBalanceAmount>50000000</reportPeriodEndActualBalanceAmount><paymentStatusLoanCode>0</paymentStatusLoanCode>
  <mostRecentDebtServiceCoverageNetOperatingIncomePercentage>1.9</mostRecentDebtServiceCoverageNetOperatingIncomePercentage>
  <property><propertyName>A</propertyName><propertyState>NY</propertyState><propertyCounty>Kings</propertyCounty><propertyTypeCode>MF</propertyTypeCode></property>
  <property><propertyName>B</propertyName><propertyState>NY</propertyState><propertyCounty>Kings</propertyCounty><propertyTypeCode>MF</propertyTypeCode></property>
 </assets>
</assetData>"""


def test_parse_and_rollup():
    loans = parse_assets(XML)
    assert len(loans) == 2 and len(loans[1]["_props"]) == 2
    props = property_rows(loans, "123")
    assert len(props) == 3 and props["balance"].tolist() == [100e6, 25e6, 25e6]
    assert props["report_end"].iloc[0] == date(2026, 10, 31)
    props["geo_id"] = ["county:36061", "county:36047", "county:36047"]
    members = {"county:36061": ["cbsa:35620", "state:36", "nation:US"], "county:36047": ["cbsa:35620", "state:36", "nation:US"]}
    obs = rollup(props, date(2026, 12, 1), date(2026, 12, 6), members)
    v = obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("cmbs_balance_usd", "cbsa:35620")] == 150e6
    assert ("cmbs_dq_pct", "county:36061") not in v.index            # fewer than 3 loans... only 1 loan
    assert v[("cmbs_balance_usd", "county:36061")] == 100e6


def test_rollup_ratios():
    rows = []
    for i, (st, bal, mat) in enumerate([("3", 100, date(2027, 3, 1)), ("0", 300, date(2032, 1, 1)), ("B", 100, date(2030, 1, 1))]):
        rows.append({"asset_number": str(i), "geo_id": "county:1", "balance": bal, "status": st, "maturity": mat, "dscr": 1.0 + i})
    obs = rollup(pd.DataFrame(rows), date(2026, 12, 1), date(2026, 12, 6), {"county:1": ["nation:US"]})
    v = obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("cmbs_dq_pct", "county:1")] == 20.0
    assert v[("cmbs_late_pct", "county:1")] == 40.0
    assert v[("cmbs_maturing_12m_pct", "nation:US")] == 20.0
    assert v[("cmbs_dscr", "county:1")] == round((100 * 1 + 300 * 2 + 100 * 3) / 500, 2)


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
