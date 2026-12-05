-- 007_app_api_json.sql: the app's data functions return one JSON value instead of rows.
-- Supabase's API caps row results at 1,000 by default; a county map frame has ~3,200 places and a place's full
-- history can pass 1,000 points, so row results would be cut off silently. One JSON value is never cut.

-- Keep internal bookkeeping out of the public API (Supabase exposes the public schema; RLS with no policies
-- means the API can neither read nor change it; the nightly job connects as the owner and is unaffected).
alter table public.schema_migrations enable row level security;

-- Growth for rates (unemployment, mortgage rate) is a point change, not a percent change.
create or replace function core.growth_rank(p_metric text, p_level text, p_start date, p_end date)
returns table (
    geo_id text, name text, start_value double precision, end_value double precision,
    total_change_pct double precision, annual_rate_pct double precision,
    rank bigint, percentile double precision, places_ranked bigint
)
language sql stable as $$
    with mk as (select metric_key, coalesce(growth, 'pct') = 'diff' as is_diff from core.metric where metric_id = p_metric),
    pts as (
        select distinct on (o.geo_key, o.period) o.geo_key, o.period, o.value
        from core.observation o
        join core.release r using (release_id)
        where r.status = 'loaded' and o.metric_key = (select metric_key from mk) and o.period in (p_start, p_end)
        order by o.geo_key, o.period, o.release_id desc
    ),
    pairs as (
        select g.geo_id, g.name, s.value as v0, e.value as v1
        from core.geography g
        join pts s on s.geo_key = g.geo_key and s.period = p_start
        join pts e on e.geo_key = g.geo_key and e.period = p_end
        where g.level = p_level and e.value is not null and s.value is not null
          and ((select is_diff from mk) or s.value > 0)
    ),
    calc as (
        select geo_id, name, v0, v1,
               case when (select is_diff from mk) then v1 - v0 else 100 * (v1 / v0 - 1) end as total_pct,
               case when (select is_diff from mk) then (v1 - v0) / greatest((p_end - p_start) / 365.25, 1e-9)
                    else 100 * (power(v1 / v0, 1 / greatest((p_end - p_start) / 365.25, 1e-9)) - 1) end as annual_pct
        from pairs
    )
    select geo_id, name, v0, v1, total_pct, annual_pct,
           rank() over (order by annual_pct desc),
           round((100 * percent_rank() over (order by annual_pct))::numeric, 1)::double precision,
           count(*) over ()
    from calc;
$$;

drop function if exists public.mm_layer(text, text, date);
drop function if exists public.mm_growth(text, text, date, date);
drop function if exists public.mm_place(text);
drop function if exists public.mm_search(text);
drop function if exists public.mm_metrics();
drop function if exists public.mm_periods(text, text);
drop function if exists public.mm_place_info(text);
drop function if exists public.mm_recent_releases(integer);

-- Layer menu: [{metric_id, name, ..., levels: {county: {first, last, periods: [dates]}}}]
create function public.mm_metrics() returns jsonb
language sql stable security definer set search_path = core, public as $$
    select coalesce(jsonb_agg(x order by x.sort, x.name), '[]'::jsonb) from (
        select m.metric_id, m.name, m.description, m.unit, m.role, m.frequency, m.growth, m.is_flow,
               s.name as source, s.homepage as source_url,
               case m.role when 'driver' then 1 when 'outcome' then 2 else 3 end as sort,
               coalesce((select jsonb_object_agg(c.level, c.periods) from (
                            select level, jsonb_agg(period order by period) periods
                            from core.metric_coverage cc where cc.metric_key = m.metric_key group by level) c),
                        '{}'::jsonb) as levels
        from core.metric m join core.source s using (source_id)
        where m.active and exists (select 1 from core.metric_coverage cc where cc.metric_key = m.metric_key)
    ) x;
$$;

-- One map frame: {code: value} for every place at one level and period
create function public.mm_layer(p_metric text, p_level text, p_period date) returns jsonb
language sql stable security definer set search_path = core, public as $$
    select coalesce(jsonb_object_agg(code, value), '{}'::jsonb) from (
        select distinct on (o.geo_key) g.code, o.value
        from core.observation o
        join core.release r using (release_id)
        join core.geography g using (geo_key)
        where o.metric_key = (select metric_key from core.metric where metric_id = p_metric)
          and o.period = p_period and g.level = p_level and r.status = 'loaded' and o.value is not null
        order by o.geo_key, o.release_id desc
    ) t;
$$;

-- Growth between two periods with rank and percentile: [{code, geo_id, name, start_value, ...}]
create function public.mm_growth(p_metric text, p_level text, p_start date, p_end date) returns jsonb
language sql stable security definer set search_path = core, public as $$
    select coalesce(jsonb_agg(jsonb_build_object(
               'code', split_part(r.geo_id, ':', 2), 'geo_id', r.geo_id, 'name', r.name,
               'start_value', r.start_value, 'end_value', r.end_value,
               'total_change_pct', r.total_change_pct, 'annual_rate_pct', r.annual_rate_pct,
               'rank', r.rank, 'percentile', r.percentile, 'places_ranked', r.places_ranked) order by r.rank),
           '[]'::jsonb)
    from core.growth_rank(p_metric, p_level, p_start, p_end) r;
$$;

-- Everything about one place (side panel): {info: {...}, series: {metric_id: [[period, value], ...]}}
create function public.mm_place(p_geo_id text) returns jsonb
language sql stable security definer set search_path = core, public as $$
    with g as (select * from core.geography where geo_id = p_geo_id),
    pts as (
        select distinct on (o.metric_key, o.period) m.metric_id, o.period, o.value
        from core.observation o
        join core.release r using (release_id)
        join core.metric m using (metric_key)
        where o.geo_key = (select geo_key from g) and r.status = 'loaded' and m.active and o.value is not null
        order by o.metric_key, o.period, o.release_id desc
    )
    select jsonb_build_object(
        'geo_id', g.geo_id, 'name', g.name, 'level', g.level, 'code', g.code,
        'bbox', case when g.geom is null then null
                     else jsonb_build_array(st_xmin(g.geom), st_ymin(g.geom), st_xmax(g.geom), st_ymax(g.geom)) end,
        'metros', (select coalesce(jsonb_agg(jsonb_build_object('geo_id', x.to_geo, 'name', mm.name)), '[]'::jsonb)
                   from core.geo_crosswalk x join core.geography mm on mm.geo_id = x.to_geo
                   where x.from_geo = g.geo_id and x.method = 'membership'),
        'series', (select coalesce(jsonb_object_agg(metric_id, pts_arr), '{}'::jsonb) from (
                      select metric_id, jsonb_agg(jsonb_build_array(period, value) order by period) pts_arr
                      from pts group by metric_id) s))
    from g;
$$;

-- Place search with a bounding box to zoom to: [{geo_id, name, level, bbox}]
create function public.mm_search(p_query text) returns jsonb
language sql stable security definer set search_path = core, public as $$
    select coalesce(jsonb_agg(jsonb_build_object('geo_id', geo_id, 'name', name, 'level', level, 'bbox', bbox)
                              order by sort, len), '[]'::jsonb)
    from (
        select g.geo_id, g.name, g.level,
               case g.level when 'state' then 1 when 'cbsa' then 2 else 3 end sort, length(g.name) len,
               jsonb_build_array(st_xmin(g.geom), st_ymin(g.geom), st_xmax(g.geom), st_ymax(g.geom)) bbox
        from core.geography g
        where g.level in ('state', 'cbsa', 'county') and g.geom is not null
          and g.name ilike '%' || replace(replace(p_query, '%', ''), '_', '') || '%'
        order by sort, len
        limit 20
    ) t;
$$;

-- What changed recently (What's new feed)
create function public.mm_recent_releases(p_limit integer default 40) returns jsonb
language sql stable security definer set search_path = core, public as $$
    select coalesce(jsonb_agg(jsonb_build_object('fetched_at', fetched_at, 'source', source, 'dataset', dataset,
                                                 'status', status, 'rows', row_count) order by fetched_at desc),
                    '[]'::jsonb)
    from (
        select r.fetched_at, s.name source, r.dataset, r.status, r.row_count
        from core.release r join core.source s using (source_id)
        where r.status <> 'loaded' or r.dataset not like 'batch-%'
        order by r.fetched_at desc limit least(greatest(p_limit, 1), 200)
    ) t;
$$;

do $$
declare f text;
begin
    foreach f in array array['mm_metrics()', 'mm_layer(text,text,date)', 'mm_growth(text,text,date,date)',
                             'mm_place(text)', 'mm_search(text)', 'mm_recent_releases(integer)']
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
