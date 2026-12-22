"""What's new: new periods, revisions and swings per update."""
from datetime import date

import pandas as pd
import pytest

from pipeline import changes, db

GEOS = [("nation:US", "nation", "US", "United States", None), ("cbsa:1", "cbsa", "1", "Alpha", None),
        ("cbsa:2", "cbsa", "2", "Beta", None), ("cbsa:3", "cbsa", "3", "Tiny", None)]


def load(conn, rows, when, sha, source="zillow", status="loaded"):
    obs = pd.DataFrame(rows, columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
    rid = db.record_release(conn, source_id=source, dataset="t", digest=sha, file_key=None, row_count=len(obs),
                            status=status, checks={"hard": ["too few places"]} if status == "held" else {})
    if status == "loaded":
        db.load_observations(conn, rid, obs)
    with conn.cursor() as cur:
        cur.execute("update core.release set fetched_at = now() - %s * interval '1 day' where release_id = %s", (when, rid))
    conn.commit()


def api(conn, sql, *args):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchone()[0]


def test_year_before():
    ms = [date(2025, 11, 1), date(2026, 10, 1)]
    assert changes.year_before(date(2026, 11, 1), ms) == date(2025, 11, 1)
    assert changes.year_before(date(2026, 10, 1), ms) is None
    assert changes.year_before(date(2026, 12, 19), [date(2025, 12, 20), date(2025, 12, 13)]) == date(2025, 12, 20)   # weekly
    assert changes.year_before(date(2028, 2, 29), [date(2027, 2, 28)]) == date(2027, 2, 28)


def test_delta():
    new, old = pd.Series([110.0, 20.0, 5.0]), pd.Series([100.0, 2.0, 0.0])
    assert changes.delta(new, old, "pct", "usd").round(6).tolist()[:2] == [10.0, 900.0]
    d = changes.delta(new, old, "pct", "units")          # 2 permits becoming 20 is not a 900% story
    assert round(d[0], 6) == 10 and d[1:].isna().all()
    assert changes.delta(new, old, "diff", "percent").tolist() == [10.0, 18.0, 5.0]


@pytest.fixture()
def loaded(conn):
    db.upsert_geographies(conn, pd.DataFrame(GEOS, columns=db.GEO_COLUMNS))
    load(conn, [("pop_total", "cbsa:1", date(2025, 7, 1), 2e6), ("pop_total", "cbsa:2", date(2025, 7, 1), 5e5),
                ("pop_total", "cbsa:3", date(2025, 7, 1), 2e4)], 20, "pop", "census_pep")
    # rents: both metros and the US at +5% a year in October 2026
    first = [("zori", g, p, v) for g in ("nation:US", "cbsa:1", "cbsa:2", "cbsa:3")
             for p, v in ((date(2025, 10, 1), 1000.0), (date(2025, 11, 1), 1000.0), (date(2026, 10, 1), 1050.0))]
    load(conn, first, 10, "a")
    # November: Alpha speeds up to +8%, Beta slows to +1%, Tiny jumps but is under the size floor; Beta's October is revised
    second = [r if not (r[1] == "cbsa:2" and r[2] == date(2026, 10, 1)) else (*r[:3], 1040.0) for r in first]
    second += [("zori", g, date(2026, 11, 1), v) for g, v in
               (("nation:US", 1060.0), ("cbsa:1", 1080.0), ("cbsa:2", 1010.0), ("cbsa:3", 2000.0))]
    load(conn, second, 1, "b")
    return conn


def test_new_period_and_revision(loaded):
    conn = loaded
    r = changes.run(conn)
    assert sorted(r["days"].values()) == [1, 1, 1] and r["left_for_next_run"] == 0
    d = api(conn, "select public.mm_data_changes(60)")
    assert len(d["days"]) == 3 and d["last_checked"]
    new = {c["level"]: c for c in d["changes"] if c["day"] == d["days"][0]["day"]}
    c = new["cbsa"]
    assert (c["kind"], c["latest_period"], c["prev_period"]) == ("new_period", "2026-11-01", "2026-10-01")
    assert (c["new_periods"], c["new_values"], c["revised_values"], c["revised_places"]) == (1, 3, 1, 1)
    assert c["summary"]["up"]["name"] == "Alpha" and round(c["summary"]["up"]["swing"], 6) == 3        # +5% to +8%
    # Beta: +1% now, against +4% at the previous reading as it stands after the revision
    assert c["summary"]["down"]["name"] == "Beta" and round(c["summary"]["down"]["swing"], 6) == -3
    assert c["summary"]["compared"] == 2                                                             # Tiny left out
    assert round(new["nation"]["summary"]["us"]["chg"], 6) == 6
    detail = {x["level"]: x["detail"] for x in api(conn, "select public.mm_data_change(%s, 'zori')", d["days"][0]["day"])}
    (rev,) = detail["cbsa"]["revisions"]
    assert (rev["name"], rev["period"], rev["old"], rev["new"]) == ("Beta", "2026-10-01", 1050, 1040)
    first = [c for c in d["changes"] if c["metric_id"] == "zori" and c["day"] == d["days"][1]["day"]]
    assert {c["kind"] for c in first} == {"new_layer"}


def test_only_new_work_and_same_day_is_redone(loaded):
    conn = loaded
    changes.run(conn)
    assert changes.run(conn)["days"] == {}
    # a second file the same day is compared with the values before that day, not with the first file
    load(conn, [("zori", "cbsa:1", date(2026, 11, 1), 1090.0)], 1, "c")
    r = changes.run(conn)
    assert len(r["days"]) == 1
    d = api(conn, "select public.mm_data_changes(60)")
    c = next(c for c in d["changes"] if c["level"] == "cbsa" and c["kind"] == "new_period")
    assert c["revised_values"] == 1 and round(c["summary"]["up"]["swing"], 6) == 4


def test_budget_carries_over(loaded):
    r = changes.run(loaded, budget=0)
    assert len(r["days"]) == 1 and r["left_for_next_run"] == 2
    assert len(changes.run(loaded)["days"]) == 2


def test_unchanged_release_and_held_files(loaded):
    conn = loaded
    changes.run(conn)
    load(conn, [("zori", "cbsa:1", date(2026, 11, 1), 1080.0)], 0, "same")         # new file, same numbers
    load(conn, [], 0, "h", source="fhfa_hpi", status="held")
    changes.run(conn)
    d = api(conn, "select public.mm_data_changes(60)")
    assert len(d["days"]) == 3                                                      # nothing changed: not listed
    assert [(h["dataset"], h["reason"]) for h in d["held"]] == [("t", "too few places")]
    load(conn, [], 0, "h2", source="fhfa_hpi")
    with conn.cursor() as cur:
        cur.execute("update core.release set fetched_at = now() where sha256 = 'h2'")
    assert api(conn, "select public.mm_data_changes(60)")["held"] == []


def test_flow_layers_compare_per_resident(conn):
    db.upsert_geographies(conn, pd.DataFrame(GEOS, columns=db.GEO_COLUMNS))
    rows = [("pop_total", "cbsa:1", date(2025, 7, 1), 2e6), ("pop_total", "cbsa:2", date(2025, 7, 1), 5e5)]
    mig = [("pop_net_intl_mig", "cbsa:1", date(2025, 7, 1), 2000.0), ("pop_net_intl_mig", "cbsa:2", date(2025, 7, 1), 0.0)]
    load(conn, rows + mig, 5, "a", "census_pep")
    load(conn, [("pop_net_intl_mig", "cbsa:1", date(2026, 7, 1), 0.0), ("pop_net_intl_mig", "cbsa:2", date(2026, 7, 1), 500.0)],
         1, "b", "census_pep")
    changes.run(conn)
    c = api(conn, "select public.mm_data_changes(60)")["changes"][0]
    assert c["summary"]["method"] == "flow"
    assert (c["summary"]["up"]["name"], c["summary"]["up"]["swing"]) == ("Beta", 1)       # +500 on 500,000 residents
    assert (c["summary"]["down"]["name"], c["summary"]["down"]["swing"]) == ("Alpha", -1)
