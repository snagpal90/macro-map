"""Database access: migrations, releases, and append-only observation loading."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import psycopg

MIGRATIONS = Path(__file__).resolve().parent.parent / "db" / "migrations"
OBS_COLUMNS = ["metric_id", "geo_id", "period", "value", "moe"]
GEO_COLUMNS = ["geo_id", "level", "code", "name", "state_fips"]


def connect() -> psycopg.Connection:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    return psycopg.connect(url)


def migrate(conn) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("create table if not exists public.schema_migrations (name text primary key, applied_at timestamptz default now())")
        cur.execute("select name from public.schema_migrations")
        done = {r[0] for r in cur.fetchall()}
        applied = []
        for f in sorted(MIGRATIONS.glob("*.sql")):
            if f.name in done:
                continue
            cur.execute(f.read_text())
            cur.execute("insert into public.schema_migrations (name) values (%s)", (f.name,))
            applied.append(f.name)
    conn.commit()
    return applied


def release_seen(conn, source_id: str, dataset: str, digest: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("select 1 from core.release where source_id=%s and dataset=%s and sha256=%s",
                    (source_id, dataset, digest))
        return cur.fetchone() is not None


def latest_values(conn, metric_ids: list[str], periods: list) -> pd.DataFrame:
    """Current latest-vintage values for the given metrics and periods (for revision checks)."""
    with conn.cursor() as cur:
        cur.execute(
            """select metric_id, geo_id, period, value from core.observation_latest
               where metric_id = any(%s) and period = any(%s)""",
            (metric_ids, periods),
        )
        rows = cur.fetchall()
    return pd.DataFrame(rows, columns=["metric_id", "geo_id", "period", "value"])


def upsert_geographies(conn, geos: pd.DataFrame) -> None:
    if geos.empty:
        return
    with conn.cursor() as cur:
        cur.executemany(
            """insert into core.geography (geo_id, level, code, name, state_fips)
               values (%s, %s, %s, %s, %s)
               on conflict (geo_id) do update set name = excluded.name""",
            [tuple(None if pd.isna(v) else v for v in r) for r in geos[GEO_COLUMNS].itertuples(index=False)],
        )


def record_release(conn, *, source_id, dataset, digest, file_key, row_count, status, checks, published_at=None) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """insert into core.release (source_id, dataset, sha256, file_key, row_count, status, checks, published_at)
               values (%s, %s, %s, %s, %s, %s, %s, %s) returning release_id""",
            (source_id, dataset, digest, file_key, row_count, status, json.dumps(checks, default=str), published_at),
        )
        return cur.fetchone()[0]


def load_observations(conn, release_id: int, obs: pd.DataFrame) -> int:
    """Insert only values that are new or differ from the latest vintage. Returns rows inserted."""
    with conn.cursor() as cur:
        cur.execute("""create temp table _incoming (metric_id text, geo_id text, period date,
                       value double precision, moe double precision) on commit drop""")
        with cur.copy("copy _incoming (metric_id, geo_id, period, value, moe) from stdin") as cp:
            for r in obs[OBS_COLUMNS].itertuples(index=False):
                cp.write_row(tuple(None if pd.isna(v) else v for v in r))
        cur.execute(
            """insert into core.observation (metric_id, geo_id, period, release_id, value, moe)
               select i.metric_id, i.geo_id, i.period, %s, i.value, i.moe
               from _incoming i
               left join core.observation_latest l
                 on l.metric_id = i.metric_id and l.geo_id = i.geo_id and l.period = i.period
               where l.metric_id is null
                  or l.value is distinct from i.value
                  or l.moe is distinct from i.moe""",
            (release_id,),
        )
        return cur.rowcount
