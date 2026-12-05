-- 003_compact_observations.sql
-- The first full load (2.7M values) took 613 MB, past Supabase's free 500 MB. Text keys repeated on every
-- row plus a second index made each value cost ~230 bytes. This rebuilds the value store with small integer
-- keys and one index (~85 bytes per value). Values are reloaded from the sources on the next run; the raw
-- files stay archived in R2.

drop function if exists core.growth_rank(text, text, date, date);
drop view if exists core.observation_latest;
drop table if exists core.observation;
truncate core.release restart identity;

alter table core.metric add column if not exists metric_key smallint generated always as identity unique;
alter table core.geography add column if not exists geo_key integer generated always as identity unique;

-- columns ordered widest first so rows pack without padding
create table core.observation (
    value       double precision,
    period      date     not null,
    geo_key     integer  not null references core.geography(geo_key),
    release_id  integer  not null references core.release(release_id),
    moe         real,
    metric_key  smallint not null references core.metric(metric_key),
    primary key (metric_key, geo_key, period, release_id)
);

-- Latest vintage of every value, with readable ids.
create view core.observation_latest as
select m.metric_id, g.geo_id, x.period, x.value, x.moe, x.release_id, x.metric_key, x.geo_key
from (
    select distinct on (o.metric_key, o.geo_key, o.period)
           o.metric_key, o.geo_key, o.period, o.value, o.moe, o.release_id
    from core.observation o
    join core.release r using (release_id)
    where r.status = 'loaded'
    order by o.metric_key, o.geo_key, o.period, o.release_id desc
) x
join core.metric m on m.metric_key = x.metric_key
join core.geography g on g.geo_key = x.geo_key;
