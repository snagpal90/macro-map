"""Projections tab: the rent growth study's app file and its copy into the database."""
import json

from pipeline import studies


def test_rent_growth_file_has_what_the_tab_reads():
    f = studies.files()
    assert "rent_growth" in f
    d = json.loads(f["rent_growth"].read_text())
    for k in ("status", "weights", "summary", "backtest", "quintiles", "layers", "flips", "readings", "caveats"):
        assert k in d, k
    assert abs(sum(abs(w["weight"]) for w in d["weights"]) - 1) < 1e-9
    assert [q["q"] for q in d["quintiles"]] == [1, 2, 3, 4, 5]
    m = d["readings"][0]["metros"]
    assert len(m) > 150 and all(x["pop"] >= 250_000 for x in m)
    assert all(x["inputs"]["rent_g1"] is not None for x in m)
    assert m[0]["score_pct"] >= m[-1]["score_pct"]


def test_sync_writes_only_on_change(conn):
    assert studies.sync(conn) == list(studies.files())
    assert studies.sync(conn) == []
    with conn.cursor() as cur:
        cur.execute("select public.mm_study('rent_growth') ->> 'status'")
        assert cur.fetchone()[0] == "parked"
