-- 004_rankings_v2.sql: growth_rank on the compact value store (same inputs and outputs as 002).
create or replace function core.growth_rank(p_metric text, p_level text, p_start date, p_end date)
returns table (
    geo_id text, name text, start_value double precision, end_value double precision,
    total_change_pct double precision, annual_rate_pct double precision,
    rank bigint, percentile double precision, places_ranked bigint
)
language sql stable as $$
    with mk as (select metric_key from core.metric where metric_id = p_metric),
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
        where g.level = p_level and s.value > 0 and e.value is not null
    ),
    calc as (
        select geo_id, name, v0, v1, 100 * (v1 / v0 - 1) as total_pct,
               100 * (power(v1 / v0, 1 / greatest((p_end - p_start) / 365.25, 1e-9)) - 1) as annual_pct
        from pairs
    )
    select geo_id, name, v0, v1, total_pct, annual_pct,
           rank() over (order by annual_pct desc),
           round((100 * percent_rank() over (order by annual_pct))::numeric, 1)::double precision,
           count(*) over ()
    from calc;
$$;
