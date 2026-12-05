-- 001_core.sql: core tables for the macro data map.
-- Design rules:
--   * Observations are append-only. Each value carries the release (vintage) it came from.
--   * Nothing is overwritten; "latest" is a view over the newest release per value.
--   * Geography ids are human-readable: '<level>:<code>' e.g. 'county:36061', 'cbsa:35620'.

create extension if not exists postgis;
create schema if not exists core;

-- Geography levels, coarse to fine. sort drives zoom fallback order in the app.
create table if not exists core.geo_level (
    code  text primary key,
    name  text not null,
    sort  int  not null unique
);
insert into core.geo_level (code, name, sort) values
    ('nation', 'United States', 0),
    ('state',  'State', 10),
    ('cbsa',   'Metro / micro area (CBSA)', 20),
    ('county', 'County', 30),
    ('zip',    'ZIP code (ZCTA)', 40),
    ('tract',  'Census tract', 50)
on conflict (code) do nothing;

create table if not exists core.geography (
    geo_id            text primary key,                 -- 'county:36061'
    level             text not null references core.geo_level(code),
    code              text not null,                    -- FIPS / CBSA / ZCTA code
    name              text not null,
    state_fips        text,                             -- null for nation / multi-state CBSAs
    boundary_vintage  int,                              -- e.g. 2020 tracts, 2023 CBSA delineation
    geom              geometry(MultiPolygon, 4326),
    centroid          geometry(Point, 4326),
    unique (level, code)
);
create index if not exists geography_level_idx on core.geography (level);
create index if not exists geography_geom_idx  on core.geography using gist (geom);

-- Maps old or other geographies onto current ones (2010 -> 2020 tracts, county -> CBSA, CT counties -> planning regions).
create table if not exists core.geo_crosswalk (
    from_geo  text not null,
    to_geo    text not null references core.geography(geo_id),
    weight    double precision not null check (weight >= 0 and weight <= 1),
    method    text not null,                            -- 'population', 'housing_units', 'area', 'membership'
    primary key (from_geo, to_geo, method)
);

create table if not exists core.source (
    source_id     text primary key,                     -- 'fred', 'census_pep', ...
    name          text not null,
    agency        text not null,
    homepage      text,
    terms_note    text,
    updated_at    timestamptz not null default now()
);

-- One row per downloaded file / API pull. Raw bytes live in R2 at file_key.
create table if not exists core.release (
    release_id    bigserial primary key,
    source_id     text not null references core.source(source_id),
    dataset       text not null,                        -- loader-defined, e.g. 'co-est2025-alldata'
    fetched_at    timestamptz not null default now(),
    published_at  date,                                 -- agency release date if known
    file_key      text,                                 -- R2 object key of the untouched raw file
    sha256        text not null,
    row_count     int,
    status        text not null check (status in ('loaded', 'held', 'failed')),
    checks        jsonb not null default '{}'::jsonb,   -- validation results
    unique (source_id, dataset, sha256)
);

-- The layer registry, synced from registry/metrics.yaml. The app reads this to build its menus.
create table if not exists core.metric (
    metric_id     text primary key,                     -- 'pop_total'
    name          text not null,
    description   text,
    unit          text not null,                        -- 'people', 'usd', 'index', 'percent', 'jobs'
    source_id     text not null references core.source(source_id),
    role          text not null check (role in ('driver', 'outcome', 'context')),
    frequency     text not null check (frequency in ('annual', 'quarterly', 'monthly', 'weekly', 'daily')),
    levels        text[] not null,                      -- geo levels this metric exists at
    growth        text not null default 'pct' check (growth in ('pct', 'diff', 'none')),
    is_flow       boolean not null default false,       -- true for flows like births; false for stocks/levels
    active        boolean not null default true,        -- false hides the layer but keeps its history
    config        jsonb not null default '{}'::jsonb,
    updated_at    timestamptz not null default now()
);

create table if not exists core.observation (
    metric_id   text   not null references core.metric(metric_id),
    geo_id      text   not null references core.geography(geo_id),
    period      date   not null,                        -- first day of the period (2025-07-01 for PEP July 1 estimates)
    release_id  bigint not null references core.release(release_id),
    value       double precision,
    moe         double precision,                       -- 90% margin of error where the source publishes one (ACS)
    primary key (metric_id, geo_id, period, release_id)
);
create index if not exists observation_lookup_idx on core.observation (metric_id, period, geo_id);

-- Latest vintage of every value.
create or replace view core.observation_latest as
select distinct on (o.metric_id, o.geo_id, o.period)
       o.metric_id, o.geo_id, o.period, o.value, o.moe, o.release_id
from core.observation o
join core.release r using (release_id)
where r.status = 'loaded'
order by o.metric_id, o.geo_id, o.period, o.release_id desc;
