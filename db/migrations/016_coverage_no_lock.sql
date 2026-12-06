-- 016: refreshing the layer menu's coverage table no longer locks out the app.
-- TRUNCATE takes an exclusive lock that is held until the nightly derive step commits (two minutes or more), so
-- anyone opening the app during that window waited on mm_metrics() until the statement timeout (seen 2026-12-06).
-- DELETE + INSERT lets readers keep seeing the previous coverage until the new one commits.
create or replace function core.refresh_coverage() returns integer
language plpgsql as $$
declare n integer;
begin
    delete from core.metric_coverage;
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
