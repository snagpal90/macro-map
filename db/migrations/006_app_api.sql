-- 006_app_api.sql: what the web app may call. Only signed-in users (role 'authenticated') can execute these;
-- the core tables themselves are not exposed. Functions run as their owner (security definer) with a fixed
-- search_path.

-- Start clean so this file can be re-run on a database that already has a later version of these functions.
drop function if exists public.mm_metrics();
drop function if exists public.mm_periods(text, text);
drop function if exists public.mm_layer(text, text, date);
drop function if exists public.mm_growth(text, text, date, date);
drop function if exists public.mm_place(text);
drop function if exists public.mm_place_info(text);
drop function if exists public.mm_search(text);
drop function if exists public.mm_recent_releases(integer);

-- Which periods each metric has at each level (refreshed nightly; keeps the time slider instant).
create table if not exists core.metric_coverage (
    metric_key  smallint not null references core.metric(metric_key),
    level       text     not null references core.geo_level(code),
    period      date     not null,
    places      integer  not null,
    primary key (metric_key, level, period)
);

create or replace function core.refresh_coverage() returns integer
language plpgsql as $$
declare n integer;
begin
    truncate core.metric_coverage;
    insert into core.metric_coverage (metric_key, level, period, places)
    select o.metric_key, g.level, o.period, count(distinct o.geo_key)
    from core.observation o
    join core.release r using (release_id)
    join core.geography g using (geo_key)
    where r.status = 'loaded' and o.value is not null
    group by 1, 2, 3;
    get diagnostics n = row_count;
    return n;
end $$;

-- Layer menu
create or replace function public.mm_metrics()
returns table (metric_id text, name text, description text, unit text, role text, frequency text,
               growth text, is_flow boolean, source text, levels jsonb)
language sql stable security definer set search_path = core, public as $$
    select m.metric_id, m.name, m.description, m.unit, m.role, m.frequency, m.growth, m.is_flow, s.name,
           coalesce((select jsonb_object_agg(level, jsonb_build_object('first', first_p, 'last', last_p, 'periods', n))
                     from (select c.level, min(c.period) first_p, max(c.period) last_p, count(*) n
                           from core.metric_coverage c where c.metric_key = m.metric_key group by c.level) x),
                    '{}'::jsonb)
    from core.metric m join core.source s using (source_id)
    where m.active
    order by case m.role when 'driver' then 1 when 'outcome' then 2 else 3 end, m.name;
$$;

create or replace function public.mm_periods(p_metric text, p_level text)
returns table (period date, places integer)
language sql stable security definer set search_path = core, public as $$
    select c.period, c.places from core.metric_coverage c
    join core.metric m using (metric_key)
    where m.metric_id = p_metric and c.level = p_level
    order by c.period;
$$;

-- One map frame: every place's value at one level and period
create or replace function public.mm_layer(p_metric text, p_level text, p_period date)
returns table (code text, value double precision)
language sql stable security definer set search_path = core, public as $$
    select distinct on (o.geo_key) g.code, o.value
    from core.observation o
    join core.release r using (release_id)
    join core.geography g using (geo_key)
    where o.metric_key = (select metric_key from core.metric where metric_id = p_metric)
      and o.period = p_period and g.level = p_level and r.status = 'loaded'
    order by o.geo_key, o.release_id desc;
$$;

-- Growth between two periods, with rank and percentile (rankings tab and growth map)
create or replace function public.mm_growth(p_metric text, p_level text, p_start date, p_end date)
returns table (code text, geo_id text, name text, start_value double precision, end_value double precision,
               total_change_pct double precision, annual_rate_pct double precision, rank bigint,
               percentile double precision, places_ranked bigint)
language sql stable security definer set search_path = core, public as $$
    select split_part(r.geo_id, ':', 2), r.geo_id, r.name, r.start_value, r.end_value, r.total_change_pct,
           r.annual_rate_pct, r.rank, r.percentile, r.places_ranked
    from core.growth_rank(p_metric, p_level, p_start, p_end) r;
$$;

-- Everything about one place (side panel)
create or replace function public.mm_place(p_geo_id text)
returns table (metric_id text, period date, value double precision)
language sql stable security definer set search_path = core, public as $$
    select distinct on (o.metric_key, o.period) m.metric_id, o.period, o.value
    from core.observation o
    join core.release r using (release_id)
    join core.metric m using (metric_key)
    where o.geo_key = (select geo_key from core.geography where geo_id = p_geo_id)
      and r.status = 'loaded' and m.active
    order by o.metric_key, o.period, o.release_id desc;
$$;

create or replace function public.mm_place_info(p_geo_id text)
returns table (geo_id text, name text, level text, metros jsonb)
language sql stable security definer set search_path = core, public as $$
    select g.geo_id, g.name, g.level,
           (select coalesce(jsonb_agg(jsonb_build_object('geo_id', x.to_geo, 'name', m.name)), '[]'::jsonb)
            from core.geo_crosswalk x join core.geography m on m.geo_id = x.to_geo
            where x.from_geo = g.geo_id and x.method = 'membership')
    from core.geography g where g.geo_id = p_geo_id;
$$;

create or replace function public.mm_search(p_query text)
returns table (geo_id text, name text, level text)
language sql stable security definer set search_path = core, public as $$
    select g.geo_id, g.name, g.level from core.geography g
    where g.level in ('state', 'cbsa', 'county') and g.boundary_vintage is not null and g.name ilike '%' || p_query || '%'
    order by case g.level when 'state' then 1 when 'cbsa' then 2 else 3 end, length(g.name)
    limit 20;
$$;

-- What changed recently (What's new feed)
create or replace function public.mm_recent_releases(p_limit integer default 30)
returns table (fetched_at timestamptz, source text, dataset text, status text, row_count integer)
language sql stable security definer set search_path = core, public as $$
    select r.fetched_at, s.name, r.dataset, r.status, r.row_count
    from core.release r join core.source s using (source_id)
    where r.status <> 'loaded' or r.dataset not like 'batch-%'
    order by r.fetched_at desc limit p_limit;
$$;

do $$
declare f text;
begin
    foreach f in array array['mm_metrics()', 'mm_periods(text,text)', 'mm_layer(text,text,date)',
                             'mm_growth(text,text,date,date)', 'mm_place(text)', 'mm_place_info(text)',
                             'mm_search(text)', 'mm_recent_releases(integer)']
    loop
        execute format('revoke all on function public.%s from public', f);
        if exists (select 1 from pg_roles where rolname = 'anon') then
            execute format('revoke all on function public.%s from anon', f);
        end if;
        if exists (select 1 from pg_roles where rolname = 'authenticated') then
            execute format('grant execute on function public.%s to authenticated', f);
        end if;
    end loop;
end $$;
