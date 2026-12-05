-- Flag sources whose newest data is older than expected, so a URL or format change can't go stale silently.
alter table core.source add column if not exists stale_after_days int;

create or replace view core.source_freshness as
select s.source_id, s.name, s.stale_after_days, max(c.period) as latest_period,
       (current_date - max(c.period)) as age_days,
       (s.stale_after_days is not null and (max(c.period) is null or current_date - max(c.period) > s.stale_after_days)) as stale
from core.source s
left join core.metric m on m.source_id = s.source_id and m.active
left join core.metric_coverage c on c.metric_key = m.metric_key
group by s.source_id, s.name, s.stale_after_days;

create or replace function public.mm_directory() returns jsonb
language sql stable security definer set search_path = core, public as $$
    select coalesce(jsonb_agg(x order by x.name), '[]'::jsonb) from (
        select m.metric_id, m.name, m.description, m.unit, m.role, m.frequency, m.growth, m.is_flow,
               m.config ->> 'status' as status,
               s.name as source, s.agency, s.homepage as source_url, s.lag,
               f.stale as check_needed, f.latest_period as source_latest, s.stale_after_days,
               (select max(r.fetched_at) from core.release r where r.source_id = s.source_id and r.status = 'loaded') as last_loaded,
               (select jsonb_object_agg(c.level, jsonb_build_object('first', c.first, 'last', c.last, 'periods', c.n, 'places', c.places))
                  from (select level, min(period) as first, max(period) as last, count(*) as n, max(places) as places
                        from core.metric_coverage cc where cc.metric_key = m.metric_key group by level) c) as coverage
        from core.metric m join core.source s using (source_id)
        left join core.source_freshness f using (source_id)
        where m.active
    ) x;
$$;
revoke all on function public.mm_directory() from public;
do $$ begin
    if exists (select 1 from pg_roles where rolname = 'anon') then revoke all on function public.mm_directory() from anon; end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then grant execute on function public.mm_directory() to authenticated; end if;
end $$;
