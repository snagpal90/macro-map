"""Market overview: every claim in a committed story resolves to a source or a figure, and stories and notes stay private."""
import json
import re

import psycopg
import pytest

from pipeline import overviews

GEO = "cbsa:47260"
TOKEN = re.compile(r"\{f:([^}\s]+)\}|\[s:([^\]\s]+)\]")


def owner(cur, uid="11111111-1111-1111-1111-111111111111"):
    cur.execute("insert into core.app_owner (user_id) values (%s) on conflict do nothing", (uid,))
    cur.execute("select set_config('request.jwt.claims', %s, false)", (json.dumps({"sub": uid, "email": "o@example.com"}),))


def metro(cur):
    cur.execute("insert into core.geography (geo_id, level, code, name) values (%s, 'cbsa', '47260', 'Test metro')", (GEO,))


@pytest.mark.parametrize("path", list(overviews.files().values()), ids=lambda p: p.stem)
def test_every_claim_is_sourced(path):
    d = json.loads(path.read_text())
    sources = {s["id"]: s for s in d["sources"]}
    blocks = [b for s in d["sections"] for b in s["blocks"]] + d["bear"] + d["change_view"]
    texts = [d["headline"], d["summary"], *(b["text"] for b in blocks), *(n["text"] for n in d["news"])]
    for t in texts:
        for fact, src in TOKEN.findall(t):
            assert (fact in d["facts"]) if fact else (src in sources), t
    for b in blocks:
        assert b["kind"] in ("evidence", "judgment")
        assert b["kind"] == "judgment" or TOKEN.search(b["text"]), f"no source: {b['text'][:80]}"
    assert all(n["source"] in sources for n in d["news"])
    assert all(s["url"].startswith("https://") and s["date"] and s["publisher"] for s in sources.values())
    assert d["bear"] and any(b["kind"] == "judgment" for b in blocks)


def test_sync_loads_a_file_once_and_waits_for_the_metro(conn):
    assert overviews.sync(conn) == []            # the metro isn't loaded yet
    with conn.cursor() as cur:
        metro(cur)
    assert overviews.sync(conn) == [GEO]
    assert overviews.sync(conn) == []


def test_stories_and_notes_are_owner_only(conn):
    with conn.cursor() as cur:
        metro(cur)
        overviews.sync(conn)
        cur.execute("select public.mm_market_overview(%s)", (GEO,))
        r = cur.fetchone()[0]
        assert r["private"] and r["story"] is None and r["notes"] == []
        for q in ("select public.mm_market_note_save('cbsa:47260', 'x')", "select public.mm_market_note_delete(1)",
                  "select public.mm_market_overview_save('cbsa:47260', '{}')"):
            with pytest.raises(psycopg.errors.RaiseException), conn.transaction():
                cur.execute(q)

        owner(cur)
        cur.execute("select public.mm_market_note_save(%s, '  5.75 caps in Ghent ')", (GEO,))
        note = cur.fetchone()[0]
        assert note["body"] == "5.75 caps in Ghent"
        doc = json.loads(overviews.files()[GEO].read_text()) | {"headline": "Newer"}
        cur.execute("select public.mm_market_overview_save(%s, %s)", (GEO, json.dumps(doc)))
        cur.execute("select public.mm_market_overview(%s)", (GEO,))
        r = cur.fetchone()[0]
        assert r["story"]["doc"]["headline"] == "Newer" and r["story"]["origin"] == "app"
        assert [v["origin"] for v in r["versions"]] == ["app", "repo"] and len(r["notes"]) == 1
        cur.execute("select public.mm_market_overview(%s, %s)", (GEO, r["versions"][1]["id"]))
        assert cur.fetchone()[0]["story"]["origin"] == "repo"
        cur.execute("select public.mm_market_note_delete(%s)", (note["id"],))
        for bad in ({"headline": "x"}, doc | {"geo_id": "cbsa:1"}):
            with pytest.raises(psycopg.errors.RaiseException), conn.transaction():
                cur.execute("select public.mm_market_overview_save(%s, %s)", (GEO, json.dumps(bad)))


def test_metro_counties_newest_and_year_earlier(conn):
    with conn.cursor() as cur:
        metro(cur)
        cur.execute("insert into core.geography (geo_id, level, code, name) values ('county:51710', 'county', '51710', 'Norfolk city, Virginia')")
        cur.execute("insert into core.geo_crosswalk values ('county:51710', %s, 1, 'membership')", (GEO,))
        cur.execute("insert into core.release (source_id, dataset, sha256, status) values ('zillow', 't', 'a', 'loaded'), ('zillow', 't', 'b', 'held') returning release_id")
        ok, held = [r[0] for r in cur.fetchall()]
        for rel, months_ago, v in ((ok, 13, 90), (ok, 12, 100), (ok, 0, 110), (held, 0, 999)):
            cur.execute("""insert into core.observation (value, period, geo_key, release_id, metric_key)
                           select %s, (date_trunc('month', current_date) - make_interval(months => %s))::date, g.geo_key, %s, m.metric_key
                           from core.geography g, core.metric m where g.geo_id = 'county:51710' and m.metric_id = 'zori'""", (v, months_ago, rel))
        cur.execute("select public.mm_metro_counties(%s, array['zori', 'zhvi'])", (GEO,))
        r = cur.fetchone()[0]
        assert [x["name"] for x in r] == ["Norfolk city, Virginia"]
        assert r[0]["vals"]["zori"][1:] == [110, 100] and "zhvi" not in r[0]["vals"]
