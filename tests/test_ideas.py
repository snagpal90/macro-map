import json

from pipeline import registry


def test_ideas_sync_keeps_app_edits(conn, tmp_path):
    (tmp_path / "registry").mkdir()
    y = tmp_path / "registry" / "ideas.yaml"
    y.write_text("ideas:\n  a:\n    title: Lidar\n    status: idea\n")
    registry.sync_ideas(conn, tmp_path)
    with conn.cursor() as cur:
        cur.execute("select public.mm_ideas()")
        ideas = cur.fetchone()[0]
        a = next(i for i in ideas if i["key"] == "a")
        cur.execute("select public.mm_idea_save(%s)", (json.dumps({"id": a["id"], "title": "Lidar layers", "status": "scoping"}),))
        registry.sync_ideas(conn, tmp_path)        # YAML unchanged: app edit stays
        cur.execute("select title, status from core.idea where key = 'a'")
        assert cur.fetchone() == ("Lidar layers", "scoping")
        y.write_text("ideas:\n  a:\n    title: Lidar\n    status: in_progress\n")
        registry.sync_ideas(conn, tmp_path)        # YAML changed: repo wins
        cur.execute("select title, status from core.idea where key = 'a'")
        assert cur.fetchone() == ("Lidar", "in_progress")
        cur.execute("select public.mm_idea_save(%s)", (json.dumps({"title": "New one", "notes": "x"}),))
        new = cur.fetchone()[0]
        assert new["status"] == "idea" and new["updated_by"] == "app"
        cur.execute("select public.mm_idea_delete(%s)", (new["id"],))
        cur.execute("select count(*) from core.idea where id = %s", (new["id"],))
        assert cur.fetchone()[0] == 0


def test_directory(conn):
    registry.sync_to_db(registry.load(), conn)
    with conn.cursor() as cur:
        cur.execute("select public.mm_directory()")
        d = cur.fetchone()[0]
    q = next(x for x in d if x["metric_id"] == "ix_active_mw")
    assert q["lag"] and q["source_url"] and q["description"]
