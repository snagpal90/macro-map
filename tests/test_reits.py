"""Schedule III parsing and place matching."""
import pandas as pd

from pipeline.loaders.sec_reit_sched3 import norm_place, parse_schedule, split_place

HTML = b"""<html><body>
<p>TABLE OF CONTENTS</p><table><tr><td>Schedule III - Real Estate and Accumulated Depreciation</td><td>F-40</td></tr></table>
<p>SCHEDULE III<br/>REAL ESTATE AND ACCUMULATED DEPRECIATION<br/>December 31, 2025 (in thousands)</p>
<table>
<tr><td></td><td></td><td></td><td></td><td colspan="2">Initial Cost to Company</td><td></td><td colspan="6">Gross Amount at Which Carried at Close of Period</td><td></td><td></td><td></td></tr>
<tr><td>Property</td><td>Location</td><td>Encumbrances</td><td></td><td>Land</td><td>Buildings and Improvements</td><td>Costs Capitalized Subsequent to Acquisition</td><td>Land</td><td></td><td>Buildings and Improvements</td><td></td><td>Total</td><td></td><td>Accumulated Depreciation</td><td>Year Built</td><td>Date Acquired</td></tr>
<tr><td>Los Angeles</td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td></tr>
<tr><td>Main St Warehouse (1)</td><td>Carson, CA</td><td>$</td><td>&#8212;</td><td>10,000</td><td>5,000</td><td>1,000</td><td>10,000</td><td>$</td><td>6,000</td><td>$</td><td>16,000</td><td>$</td><td>(2,000)</td><td>1985</td><td>2014</td></tr>
<tr><td>Harbor Distribution</td><td>Seattle, Washington</td><td>$</td><td>4,500</td><td>3,000</td><td>7,000</td><td>500</td><td>3,000</td><td>$</td><td>7,500</td><td>$</td><td>10,500</td><td>$</td><td>1,500</td><td>2001</td><td>3/15/2019</td></tr>
<tr><td>Total</td><td></td><td>$</td><td>4,500</td><td>13,000</td><td>12,000</td><td>1,500</td><td>13,000</td><td>$</td><td>13,500</td><td>$</td><td>26,500</td><td>$</td><td>3,500</td><td></td><td></td></tr>
</table>
<table><tr><td>Balance at beginning of year</td><td>1,000</td><td>2,000</td><td>3,000</td></tr><tr><td>Balance at end of year</td><td>1,500</td><td>2,500</td><td>3,500</td></tr></table>
</body></html>"""


def test_parse_schedule():
    df, notes = parse_schedule(HTML)
    assert notes["tables"] == 1 and len(df) == 2 and notes["units"] == 1000
    assert notes["total_match"] == 1.0
    a = df.iloc[0]
    assert a["name"] == "Main St Warehouse" and a["location_text"] == "Carson, CA" and a["group_label"] == "Los Angeles"
    assert a["gross_total"] == 16_000_000 and a["initial_land"] == 10_000_000 and a["initial_bldg"] == 5_000_000
    assert a["accum_depr"] == -2_000_000 and pd.isna(a["encumbrances"]) and a["year_built"] == 1985 and a["year_acquired"] == 2014
    b = df.iloc[1]
    assert b["encumbrances"] == 4_500_000 and b["gross_land"] == 3_000_000 and b["year_acquired"] == 2019


def test_places():
    assert split_place("Carson, CA") == ("Carson", "CA")
    assert split_place("Seattle, Washington (2)") == ("Seattle", "WA")
    assert split_place("Texas") == (None, "TX")
    assert split_place("Northern New Jersey") == (None, None)
    assert norm_place("Los Angeles city") == "los angeles" and norm_place("Saint Louis city") == "st. louis"


def test_write_and_mm_reit(conn, monkeypatch):
    import io
    import json
    import zipfile

    from pipeline import registry
    from pipeline.loaders.base import RawFile
    from pipeline.loaders.sec_reit_sched3 import SecReitSched3Loader

    monkeypatch.setattr(SecReitSched3Loader, "gazetteer",
                        lambda self: {("carson", "CA"): (33.83, -118.26), ("seattle", "WA"): (47.6, -122.33)})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("meta.json", json.dumps({"ticker": "TST", "cik": 1, "name": "Test REIT", "sector": "Industrial",
                                            "accession": "0000000001-26-000001", "filed": "2026-02-15", "url": "https://x", "v": 1}))
        z.writestr("10k.html", HTML)
    ld = SecReitSched3Loader(registry.load().metrics_for("sec_reit_sched3", live_only=False))
    p = ld.parse(RawFile(dataset="TST", data=buf.getvalue(), ext="zip", url="https://x"))
    assert p.write(conn) == 2
    with conn.cursor() as cur:
        cur.execute("select public.mm_reit('tst')")
        r = cur.fetchone()[0]
        cur.execute("select public.mm_reits()")
        lst = cur.fetchone()[0]
        cur.execute("select public.mm_reit_points()")
        pts = cur.fetchone()[0]
    assert r["properties"] == 2 and r["located"] == 2 and len(r["rows"]) == 2
    assert r["rows"][0]["city"] == "Carson" and r["rows"][1]["state"] == "WA" and r["rows"][0]["year_built"] == 1985
    assert r["totals"]["gross_total"] == 26_500_000
    assert lst[0]["ticker"] == "TST" and len(pts) == 2
