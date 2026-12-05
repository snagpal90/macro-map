-- 008_flow_rankings.sql: rankings for flow metrics with no growth rate (net domestic / international migration).
-- Over a window (start, end] they add up: cumulative net migration, and the same per 1,000 residents at the start
-- (population from pop_total), so a small county and Maricopa can be compared.
create or replace function public.mm_flow_rank(p_metric text, p_level text, p_start date, p_end date) returns jsonb
language sql stable security definer set search_path = core, public as $$
    with mk as (select metric_key from core.metric where metric_id = p_metric),
    pk as (select metric_key from core.metric where metric_id = 'pop_total'),
    pts as (
        select distinct on (o.geo_key, o.period) o.geo_key, o.period, o.value
        from core.observation o join core.release r using (release_id)
        where r.status = 'loaded' and o.metric_key = (select metric_key from mk)
          and o.period > p_start and o.period <= p_end and o.value is not null
        order by o.geo_key, o.period, o.release_id desc
    ),
    pop as (
        select distinct on (o.geo_key) o.geo_key, o.value
        from core.observation o join core.release r using (release_id)
        where r.status = 'loaded' and o.metric_key = (select metric_key from pk) and o.period = p_start
        order by o.geo_key, o.release_id desc
    ),
    sums as (
        select g.code, g.geo_id, g.name, sum(p.value) total, count(*) n, max(pop.value) pop0
        from pts p join core.geography g using (geo_key) left join pop on pop.geo_key = p.geo_key
        where g.level = p_level
        group by 1, 2, 3
    ),
    ranked as (
        select *, case when pop0 > 0 then 1000 * total / pop0 end per_1k from sums
    ),
    final as (
        select *, rank() over (order by coalesce(per_1k, total) desc nulls last) rnk,
               round((100 * percent_rank() over (order by coalesce(per_1k, total)))::numeric, 1)::float8 pctl,
               count(*) over () cnt
        from ranked
    )
    select coalesce(jsonb_agg(jsonb_build_object(
               'code', code, 'geo_id', geo_id, 'name', name, 'total', total, 'periods', n,
               'start_population', pop0, 'per_1k', per_1k,
               'rank', rnk, 'percentile', pctl, 'places_ranked', cnt) order by rnk), '[]'::jsonb)
    from final;
$$;

revoke all on function public.mm_flow_rank(text, text, date, date) from public;
do $$ begin
    if exists (select 1 from pg_roles where rolname = 'anon') then
        revoke all on function public.mm_flow_rank(text, text, date, date) from anon;
    end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then
        grant execute on function public.mm_flow_rank(text, text, date, date) to authenticated;
    end if;
end $$;
