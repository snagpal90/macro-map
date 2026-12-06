-- Keep the app responsive while the nightly job runs (2026-12-06: the app timed out during the job's whole-table
-- scans). Coverage is now refreshed only for layers whose source loaded something since the last refresh, and
-- signed-in app requests get a longer statement limit.
create table if not exists core.coverage_state (
    id            smallint primary key default 1 check (id = 1),
    refreshed_at  timestamptz
);
insert into core.coverage_state (id, refreshed_at) values (1, null) on conflict do nothing;
alter table core.coverage_state enable row level security;

-- Sources with a loaded release since the last coverage refresh (all sources on the first run)
create or replace function core.changed_sources() returns text[]
language sql stable as $$
    select coalesce(array_agg(distinct r.source_id), '{}')
    from core.release r, core.coverage_state s
    where r.status = 'loaded' and (s.refreshed_at is null or r.fetched_at > s.refreshed_at);
$$;

drop function if exists core.refresh_coverage();
create or replace function core.refresh_coverage() returns integer
language plpgsql as $$
declare n integer; k smallint;
begin
    n := 0;
    for k in select m.metric_key from core.metric m where m.source_id = any(core.changed_sources())
             or not exists (select 1 from core.metric_coverage c where c.metric_key = m.metric_key)
    loop
        delete from core.metric_coverage where metric_key = k;
        insert into core.metric_coverage (metric_key, level, period, places)
        select o.metric_key, g.level, o.period, count(distinct o.geo_key)
        from core.observation o
        join core.release r using (release_id)
        join core.geography g using (geo_key)
        where o.metric_key = k and r.status = 'loaded' and o.value is not null
        group by 1, 2, 3;
        n := n + 1;
    end loop;
    update core.coverage_state set refreshed_at = now();
    return n;
end $$;

-- Supabase's default for signed-in requests is 8 seconds; a busy moment shouldn't blank the app
do $$ begin
    alter role authenticated set statement_timeout = '30s';
exception when others then
    raise notice 'could not change the authenticated statement timeout: %', sqlerrm;
end $$;
notify pgrst, 'reload config';
