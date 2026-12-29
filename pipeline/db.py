"""Database access: migrations, releases, and append-only observation loading."""
from __future__ import annotations

import json
import os
from urllib.parse import quote, unquote
from pathlib import Path

import pandas as pd
import psycopg

MIGRATIONS = Path(__file__).resolve().parent.parent / "db" / "migrations"
OBS_COLUMNS = ["metric_id", "geo_id", "period", "value", "moe"]
GEO_COLUMNS = ["geo_id", "level", "code", "name", "state_fips"]


def clean_url(raw: str) -> str:
    """Tolerate common copy-paste slips: surrounding spaces, quotes, backticks, a 'DATABASE_URL=' prefix."""
    url = raw.strip().strip("`'\"").strip()
    if url.upper().startswith("DATABASE_URL="):
        url = url.split("=", 1)[1].strip().strip("`'\"")
    return encode_password(url)


def encode_password(url: str) -> str:
    """Percent-encode the password so symbols like @ # / ? : don't break the address.

    Splits on the LAST @ (hosts never contain @), so any character is allowed in the password.
    """
    scheme, sep, rest = url.partition("://")
    if not sep or "@" not in rest:
        return url
    userinfo, _, hostpart = rest.rpartition("@")
    user, colon, password = userinfo.partition(":")
    if not colon:
        return url
    password = unquote(password)  # avoid double-encoding a password that was already encoded
    return f"{scheme}://{user}:{quote(password, safe='')}@{hostpart}"


def describe_url_problem(url: str) -> str | None:
    """Explains what is wrong with the connection string without printing it."""
    if not url.startswith(("postgresql://", "postgres://")):
        return "it does not start with postgresql:// (check that the whole string was copied)"
    if "[" in url or "]" in url:
        return "it still contains square brackets; replace [YOUR-PASSWORD], brackets included, with the password"
    if "@" not in url:
        return "it has no @ between the password and the host; copy the whole Session pooler string again"
    if ":6543/" in url:
        return "it uses port 6543 (transaction pooler); copy the Session pooler string (port 5432) instead"
    return None


def connect() -> psycopg.Connection:
    raw = os.environ.get("DATABASE_URL")
    if not raw:
        raise SystemExit("DATABASE_URL is not set")
    url = clean_url(raw)
    problem = describe_url_problem(url)
    if problem:
        raise SystemExit(f"DATABASE_URL looks wrong: {problem}")
    conn = psycopg.connect(url)
    with conn.cursor() as cur:
        # the pipeline is a batch job: no per-statement time limit (the app's own requests keep theirs)
        cur.execute("set statement_timeout = 0")
        # PostGIS is in public today and moves to extensions (migration 036); find it in either place
        cur.execute("set search_path = public, extensions")
    conn.commit()
    return conn


def migrate(conn) -> list[str]:
    with conn.cursor() as cur:
        # Supabase switches an over-quota free database to read-only; migrations that shrink it must still run
        cur.execute("set session characteristics as transaction read write")
        # two workflows can start at once after a merge (nightly, deals, places): the second waits here, then
        # sees what the first applied
        cur.execute("select pg_advisory_xact_lock(7340801)")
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
    """True when this exact file is already loaded. A held file is not 'seen': every run checks it again, so it
    keeps failing the run until it passes and loads once the check (or the data it is compared with) changes."""
    with conn.cursor() as cur:
        cur.execute("""select 1 from core.release where source_id=%s and dataset=%s and sha256=%s
                       and status = 'loaded'""",
                    (source_id, dataset, digest))
        return cur.fetchone() is not None


def latest_values(conn, metric_ids: list[str], periods: list) -> pd.DataFrame:
    """Current latest-vintage values for the given metrics and periods (for revision checks)."""
    with conn.cursor() as cur:
        cur.execute(
            """select distinct on (o.metric_key, o.geo_key, o.period) m.metric_id, g.geo_id, o.period, o.value
               from core.observation o
               join core.release r using (release_id)
               join core.metric m on m.metric_key = o.metric_key
               join core.geography g on g.geo_key = o.geo_key
               where r.status = 'loaded' and m.metric_id = any(%s) and o.period = any(%s)
               order by o.metric_key, o.geo_key, o.period, o.release_id desc""",
            (metric_ids, periods),
        )
        rows = cur.fetchall()
    return pd.DataFrame(rows, columns=["metric_id", "geo_id", "period", "value"])


def place_counts(conn, metric_ids: list[str]) -> dict:
    """{metric_id: {level: number of places}} in each metric's latest loaded period, per level."""
    with conn.cursor() as cur:
        cur.execute(
            """with x as (
                   select m.metric_id, g.level, o.period, count(distinct o.geo_key) as n
                   from core.observation o
                   join core.release r using (release_id)
                   join core.metric m on m.metric_key = o.metric_key
                   join core.geography g on g.geo_key = o.geo_key
                   where r.status = 'loaded' and m.metric_id = any(%s) and o.value is not null
                   group by 1, 2, 3)
               select distinct on (metric_id, level) metric_id, level, n from x order by metric_id, level, period desc""",
            (metric_ids,),
        )
        out: dict = {}
        for mid, level, n in cur.fetchall():
            out.setdefault(mid, {})[level] = int(n)
    return out


def upsert_geographies(conn, geos: pd.DataFrame) -> None:
    if geos.empty:
        return
    with conn.cursor() as cur:
        cur.executemany(
            """insert into core.geography (geo_id, level, code, name, state_fips)
               values (%s, %s, %s, %s, %s)
               on conflict (geo_id) do update
                 set name = case when core.geography.boundary_vintage is null then excluded.name
                                 else core.geography.name end""",
            [tuple(None if pd.isna(v) else v for v in r) for r in geos[GEO_COLUMNS].itertuples(index=False)],
        )


def record_release(conn, *, source_id, dataset, digest, file_key, row_count, status, checks, published_at=None) -> int:
    """Records a file and returns its release_id. A file that was held before and is still held keeps its row and
    first-seen date. One that now loads gets a new row, because the newest release_id decides the current value."""
    with conn.cursor() as cur:
        if status == "loaded":   # held rows never carry observations, so this can't remove data
            cur.execute("""delete from core.release where source_id=%s and dataset=%s and sha256=%s
                           and status <> 'loaded'""", (source_id, dataset, digest))
        else:
            cur.execute("""update core.release set file_key=%s, row_count=%s, status=%s, checks=%s
                           where source_id=%s and dataset=%s and sha256=%s and status <> 'loaded'
                           returning release_id""",
                        (file_key, row_count, status, json.dumps(checks, default=str), source_id, dataset, digest))
            row = cur.fetchone()
            if row:
                return row[0]
        cur.execute(
            """insert into core.release (source_id, dataset, sha256, file_key, row_count, status, checks, published_at)
               values (%s, %s, %s, %s, %s, %s, %s, %s) returning release_id""",
            (source_id, dataset, digest, file_key, row_count, status, json.dumps(checks, default=str), published_at),
        )
        return cur.fetchone()[0]


CHUNK_ROWS = 250_000


def load_observations(conn, release_id: int, obs: pd.DataFrame) -> int:
    """Insert only values that are new or differ from the latest vintage. Returns rows inserted.

    Big loads (tract layers) go in one metric-and-period slice at a time, with no statement time limit, so a single
    statement never runs long enough to be cancelled and the database writes its log in smaller pieces."""
    if len(obs) <= CHUNK_ROWS:
        return _load_chunk(conn, release_id, obs)
    total, part = 0, []
    for _, g in obs.groupby(["metric_id", "period"], sort=False):
        part.append(g)
        if sum(len(x) for x in part) >= CHUNK_ROWS:
            total += _load_chunk(conn, release_id, pd.concat(part))
            part = []
    if part:
        total += _load_chunk(conn, release_id, pd.concat(part))
    return total


def _load_chunk(conn, release_id: int, obs: pd.DataFrame) -> int:
    with conn.cursor() as cur:
        cur.execute("set local statement_timeout = 0")
        cur.execute("drop table if exists pg_temp._incoming")
        cur.execute("""create temp table _incoming (metric_id text, geo_id text, period date,
                       value double precision, moe real)""")
        with cur.copy("copy _incoming (metric_id, geo_id, period, value, moe) from stdin") as cp:
            for r in obs[OBS_COLUMNS].itertuples(index=False):
                cp.write_row(tuple(None if pd.isna(v) else v for v in r))
        cur.execute(
            """with inc as (
                   select m.metric_key, g.geo_key, i.period, i.value, i.moe
                   from _incoming i
                   join core.metric m on m.metric_id = i.metric_id
                   join core.geography g on g.geo_id = i.geo_id
               ),
               cur_latest as (
                   select distinct on (o.metric_key, o.geo_key, o.period) o.metric_key, o.geo_key, o.period, o.value, o.moe
                   from core.observation o
                   join core.release r using (release_id)
                   where r.status = 'loaded'
                     and o.metric_key in (select distinct metric_key from inc)
                     and o.period in (select distinct period from inc)
                   order by o.metric_key, o.geo_key, o.period, o.release_id desc
               )
               insert into core.observation (metric_key, geo_key, period, release_id, value, moe)
               select inc.metric_key, inc.geo_key, inc.period, %s, inc.value, inc.moe
               from inc
               left join cur_latest l using (metric_key, geo_key, period)
               where l.metric_key is null
                  or l.value is distinct from inc.value
                  or l.moe is distinct from inc.moe""",
            (release_id,),
        )
        n = cur.rowcount
        cur.execute("drop table pg_temp._incoming")
        return n


def known_geo_ids(conn, ids: list[str]) -> set[str]:
    with conn.cursor() as cur:
        cur.execute("select geo_id from core.geography where geo_id = any(%s)", (ids,))
        return {r[0] for r in cur.fetchall()}


def replace_crosswalk(conn, xw: pd.DataFrame, method: str) -> int:
    """Swap in the current county-to-metro membership. Rows whose places are unknown are skipped."""
    with conn.cursor() as cur:
        cur.execute("delete from core.geo_crosswalk where method = %s", (method,))
        cur.executemany(
            """insert into core.geo_crosswalk (from_geo, to_geo, weight, method)
               select %s, %s, %s, %s where exists (select 1 from core.geography where geo_id = %s)
               on conflict do nothing""",
            [(r.from_geo, r.to_geo, r.weight, r.method, r.to_geo) for r in xw.itertuples(index=False)],
        )
        cur.execute("select count(*) from core.geo_crosswalk where method = %s", (method,))
        return cur.fetchone()[0]


def replace_flows(conn, flows: pd.DataFrame, keep_years: int) -> int:
    """Swap in one year of county-to-county migration pairs; keep only the newest `keep_years` years."""
    if flows.empty:
        return 0
    year = int(flows["year"].iloc[0])
    with conn.cursor() as cur:
        cur.execute("delete from core.migration_flow where year = %s", (year,))
        with cur.copy("copy core.migration_flow (year, from_geo, to_geo, people, agi) from stdin") as cp:
            for r in flows[["year", "from_geo", "to_geo", "people", "agi"]].itertuples(index=False):
                cp.write_row(tuple(int(v) if i in (0, 3, 4) else v for i, v in enumerate(r)))
        cur.execute("""delete from core.migration_flow where year <= (select max(year) from core.migration_flow) - %s""",
                    (keep_years,))
        cur.execute("select count(*) from core.migration_flow where year = %s", (year,))
        return cur.fetchone()[0]
