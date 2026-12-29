"""The app keeps working when PostGIS moves from public to extensions (migration 036)."""
from tests.test_sites import OWNER, as_user


def test_every_pinned_search_path_includes_extensions(conn):
    with conn.cursor() as cur:
        cur.execute("""select p.oid::regprocedure::text, c
                       from pg_proc p join pg_namespace n on n.oid = p.pronamespace, unnest(p.proconfig) c
                       where n.nspname in ('core', 'public') and c like 'search_path=%'""")
        pinned = cur.fetchall()
    assert len(pinned) > 30
    assert [f for f, c in pinned if "extensions" not in c] == []


def test_functions_work_after_postgis_moves(conn):
    as_user(conn, OWNER, owner=True)
    with conn.cursor() as cur:
        # what Supabase Support runs; rolled back below, so other tests keep PostGIS in public
        cur.execute("update pg_extension set extrelocatable = true where extname = 'postgis'")
        cur.execute("alter extension postgis set schema extensions")
        cur.execute('alter extension postgis update to "ANY"')   # rebuilds PostGIS's own functions for the new schema
        cur.execute("alter extension postgis update")
        cur.execute("select to_regclass('public.spatial_ref_sys'), to_regclass('extensions.spatial_ref_sys')")
        old, new = cur.fetchone()
        assert old is None and new is not None

        cur.execute("""insert into core.geography (geo_id, level, code, name, geom, centroid) values
            ('county:99001', 'county', '99001', 'Test County',
             st_multi(st_makeenvelope(-84.6, 33.6, -84.0, 34.0, 4326)), st_setsrid(st_makepoint(-84.3, 33.8), 4326)),
            ('cbsa:99000', 'cbsa', '99000', 'Test Metro',
             st_multi(st_makeenvelope(-85, 33, -83, 35, 4326)), st_setsrid(st_makepoint(-84, 34), 4326))""")
        cur.execute("select core.ensure_membership()")
        cur.execute("select count(*) from core.geo_crosswalk where from_geo = 'county:99001' and to_geo = 'cbsa:99000'")
        assert cur.fetchone()[0] == 1
        cur.execute("select public.mm_place('county:99001')::text")
        assert "-84.6" in cur.fetchone()[0]
        cur.execute("select public.mm_search('Test Metro')::text")
        assert "cbsa:99000" in cur.fetchone()[0]
        cur.execute("select public.mm_site(33.8, -84.3, null)")
        assert cur.fetchone()[0] is not None
    conn.rollback()
