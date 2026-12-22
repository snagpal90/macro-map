"""End-to-end against a real Postgres: append-only vintages, unchanged-value dedup, rankings."""
from datetime import date

import pandas as pd

from pipeline import db


def _load(conn, rows, sha):
    obs = pd.DataFrame(rows, columns=["metric_id", "geo_id", "period", "value"]).assign(moe=None)
    geos = pd.DataFrame({"geo_id": obs["geo_id"].unique()})
    geos["level"] = geos["geo_id"].str.split(":").str[0]
    geos["code"] = geos["geo_id"].str.split(":").str[1]
    geos["name"] = geos["code"]
    geos["state_fips"] = None
    db.upsert_geographies(conn, geos)
    rid = db.record_release(conn, source_id="census_pep", dataset="state-test", digest=sha, file_key=None,
                            row_count=len(obs), status="loaded", checks={})
    n = db.load_observations(conn, rid, obs)
    conn.commit()
    return rid, n


def test_vintages_and_rankings(conn):
    y0, y5 = date(2020, 7, 1), date(2025, 7, 1)
    v1 = [("pop_total", "state:01", y0, 100.0), ("pop_total", "state:01", y5, 110.0),
          ("pop_total", "state:02", y0, 100.0), ("pop_total", "state:02", y5, 130.0),
          ("pop_total", "state:03", y0, 100.0), ("pop_total", "state:03", y5, 95.0)]
    _, n1 = _load(conn, v1, "a" * 64)
    assert n1 == 6

    # next vintage revises one value; the five unchanged values are not stored again
    v2 = [r if r[1] != "state:01" or r[2] != y5 else ("pop_total", "state:01", y5, 112.0) for r in v1]
    rid2, n2 = _load(conn, v2, "b" * 64)
    assert n2 == 1

    with conn.cursor() as cur:
        cur.execute("select value, release_id from core.observation_latest where geo_id='state:01' and period=%s", (y5,))
        assert cur.fetchone() == (112.0, rid2)
        cur.execute("""select count(*) from core.observation o join core.geography g using (geo_key)
                       where g.geo_id='state:01' and o.period=%s""", (y5,))
        assert cur.fetchone()[0] == 2  # both vintages kept
        cur.execute("select geo_id, rank, percentile from core.growth_rank('pop_total','state',%s,%s) order by rank",
                    (y0, y5))
        ranks = cur.fetchall()
    assert [r[0] for r in ranks] == ["state:02", "state:01", "state:03"]
    assert ranks[0][2] == 100.0 and ranks[-1][2] == 0.0


def test_big_loads_go_in_slices(conn, monkeypatch):
    monkeypatch.setattr(db, "CHUNK_ROWS", 2)
    y0, y5 = date(2020, 7, 1), date(2025, 7, 1)
    rows = [("pop_total", f"state:0{i}", y, float(i)) for i in range(1, 4) for y in (y0, y5)]
    _, n = _load(conn, rows, "c" * 64)
    assert n == 6
    _, n2 = _load(conn, rows, "d" * 64)
    assert n2 == 0


def test_held_file_is_rechecked_until_it_loads(conn):
    key = dict(source_id="census_pep", dataset="state-v2026", digest="d1")
    rec = dict(file_key=None, row_count=3)
    held = db.record_release(conn, **key, **rec, status="held", checks={"ok": False, "hard": ["first"]})
    assert not db.release_seen(conn, "census_pep", "state-v2026", "d1")

    # still held the next night: same row, fresh checks
    assert db.record_release(conn, **key, **rec, status="held", checks={"ok": False, "hard": ["second"]}) == held
    # another file loads in between, then the held one passes: it must rank as the newest vintage
    _, n = _load(conn, [("pop_total", "state:01", date(2026, 7, 1), 100.0)], "between")
    assert n == 1
    loaded = db.record_release(conn, **key, **rec, status="loaded", checks={"ok": True})
    assert loaded > held and db.release_seen(conn, "census_pep", "state-v2026", "d1")
    with conn.cursor() as cur:
        cur.execute("select release_id, status from core.release where dataset = 'state-v2026'")
        assert cur.fetchall() == [(loaded, "loaded")]
        cur.execute("select max(release_id) from core.release")
        assert cur.fetchone()[0] == loaded
