import os

import pytest

from pipeline import db, registry


@pytest.fixture()
def conn():
    """A clean database. Needs TEST_DATABASE_URL (a throwaway Postgres with PostGIS)."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    os.environ["DATABASE_URL"] = url
    c = db.connect()
    with c.cursor() as cur:
        cur.execute("drop schema if exists core cascade; drop table if exists public.schema_migrations")
    c.commit()
    db.migrate(c)
    registry.sync_to_db(registry.load(), c)
    yield c
    c.close()
