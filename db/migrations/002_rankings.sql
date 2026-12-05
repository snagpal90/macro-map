-- 002_rankings.sql: growth rankings with percentiles, any metric, any level, any window.
-- Example: top states by population growth over 5 years ending 2025:
--   select * from core.growth_rank('pop_total', 'state', date '2020-07-01', date '2025-07-01') order by rank limit 10;

create or replace function core.growth_rank(
    p_metric  text,
    p_level   text,
    p_start   date,
    p_end     date
)
returns table (
    geo_id             text,
    name               text,
    start_value        double precision,
    end_value          double precision,
    total_change_pct   double precision,
    annual_rate_pct    double precision,
    rank               bigint,
    percentile         double precision,   -- 100 = fastest growth, 0 = slowest
    places_ranked      bigint
)
language sql stable as $$
    with years as (
        select greatest((p_end - p_start) / 365.25, 1e-9) as y
    ),
    pairs as (
        select g.geo_id, g.name, s.value as v0, e.value as v1
        from core.geography g
        join core.observation_latest s on s.geo_id = g.geo_id and s.metric_id = p_metric and s.period = p_start
        join core.observation_latest e on e.geo_id = g.geo_id and e.metric_id = p_metric and e.period = p_end
        where g.level = p_level and s.value > 0 and e.value is not null
    ),
    calc as (
        select p.geo_id, p.name, p.v0, p.v1,
               100 * (p.v1 / p.v0 - 1) as total_pct,
               100 * (power(p.v1 / p.v0, 1 / y.y) - 1) as annual_pct
        from pairs p cross join years y
    )
    select geo_id, name, v0, v1, total_pct, annual_pct,
           rank() over (order by annual_pct desc),
           round((100 * percent_rank() over (order by annual_pct))::numeric, 1)::double precision,
           count(*) over ()
    from calc;
$$;
