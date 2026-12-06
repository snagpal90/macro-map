from datetime import date

from pipeline.loaders.uscourts_bankruptcy import quarters, rows_from_text

TEXT = """DISTRICT OF
COLUMBIA
11001 637 457 57 123 0 83 32 50 1 0 554 425 7 122
MIAMI-DADE 12086* 1 0 1 0 0 1 0 1 0 0 0 - - -
PRINCE GEORGE'S 24033* 16 10 1 5 0 2 1 1 0 0 14 9 0 5
COLONIAL HEIGHTS
(CITY)
51570* 1 1 0 0 0 0 - - - - 1 1 0 0
DC 685 483 71 131 0 104 39 64 1 0 581 444 7 130
MIAMI-DADE 12086 10,402 4,000 300 6,000 102 500 200 250 40 10 9,902 3,800 50 5,960
Total 500,000 300,000 7,000 190,000 3,000 20,000 10,000 6,000 3,000 1,000 480,000 290,000 1,000 187,000
"""


def test_rows():
    df = rows_from_text(TEXT).set_index("fips")
    assert df.loc["11001", "b_all"] == 83 and df.loc["11001", "ch11"] == 57
    assert df.loc["12086", "all"] == 10_403          # filed in two districts, added up
    assert df.loc["12086", "c_all"] == 9_902           # '-' counts as 0
    assert "51570" in df.index and len(df) == 4         # subtotal and Total rows skipped


def test_quarters():
    q = quarters(date(2026, 12, 6))
    assert q[0] == date(2019, 3, 1) and q[-1] == date(2026, 9, 1)


def test_categorize_and_state():
    from pipeline.loaders.courtlistener_ch11 import categorize, state_of
    assert categorize("Hilton Garden Inn Midtown LLC")[0] == "Hotel"
    assert categorize("Sunrise Senior Living of Ohio")[0] == "Senior living & healthcare"
    assert categorize("Big Lots Stores, Inc.")[0] == "Retail"
    assert categorize("1250 Broadway Avenue Owner LLC")[0] == "Real estate owner"
    assert categorize("Parkview Apartments LP")[0] == "Multifamily"
    assert categorize("John Smith")[0] == "Other"
    assert state_of("txsb") == "TX" and state_of("deb") == "DE" and state_of("ca9") is None


def test_cases_write(conn):
    import json

    from pipeline import registry
    from pipeline.loaders.base import RawFile
    from pipeline.loaders.courtlistener_ch11 import CourtListenerCh11Loader
    res = [{"docket_id": 1, "caseName": "Tower Plaza Owner LLC", "court_id": "nysb", "dateFiled": date.today().isoformat(),
            "docketNumber": "26-10001", "docket_absolute_url": "/docket/1/tower-plaza/"},
           {"docket_id": 2, "caseName": "Jane Doe", "court_id": "flsb", "dateFiled": date.today().isoformat()}]
    ld = CourtListenerCh11Loader(registry.load().metrics_for("courtlistener"))
    p = ld.parse(RawFile("ch11-x", json.dumps(res).encode(), "json"))
    assert p.write(conn) == 2
    with conn.cursor() as cur:
        cur.execute("select public.mm_bankruptcies(30, false)")
        out = cur.fetchone()[0]
    assert [c["case_name"] for c in out["cases"]] == ["Tower Plaza Owner LLC"] and out["total_other"] == 1
    assert out["cases"][0]["url"] == "https://www.courtlistener.com/docket/1/tower-plaza/"
