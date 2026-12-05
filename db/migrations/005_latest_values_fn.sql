-- 005: fast latest-vintage values for one metric (uses the primary key; the general view scans everything).
create or replace function core.latest_values(p_metric text)
returns table (geo_key integer, period date, value double precision)
language sql stable as $$
    select distinct on (o.geo_key, o.period) o.geo_key, o.period, o.value
    from core.observation o
    join core.release r using (release_id)
    where r.status = 'loaded'
      and o.metric_key = (select metric_key from core.metric where metric_id = p_metric)
    order by o.geo_key, o.period, o.release_id desc
$$;
