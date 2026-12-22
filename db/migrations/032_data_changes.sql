-- What's new: what each feed update changed (pipeline/changes.py).
-- The value store already keeps every past value with the release it came from, so nothing is copied here: these
-- tables hold a small summary per layer, geography level and day, worked out once by the nightly job so the app
-- never has to scan the value store.
create table if not exists core.data_change (
    day             date     not null,              -- New York date of the update
    metric_key      smallint not null references core.metric(metric_key),
    level           text     not null references core.geo_level(code),
    kind            text     not null check (kind in ('new_layer', 'new_period', 'revised', 'filled')),
    latest_period   date,                           -- newest period once this update was in
    prev_period     date,                           -- newest period before it (null for a new layer)
    new_periods     int      not null default 0,    -- periods this level did not have before
    new_values      int      not null default 0,
    revised_values  int      not null default 0,    -- values already published that the source changed
    revised_places  int      not null default 0,
    summary         jsonb    not null default '{}'::jsonb,   -- one-line facts for the list
    detail          jsonb    not null default '{}'::jsonb,   -- biggest swings and revisions
    primary key (day, metric_key, level)
);
-- One row per day already worked out. A day is redone when more releases arrive on it.
create table if not exists core.data_change_day (
    day              date primary key,
    last_release_id  bigint not null,
    updated_at       timestamptz not null,          -- when the last release of the day was loaded
    releases         int not null
);
create table if not exists core.data_change_state (
    id smallint primary key default 1 check (id = 1), last_checked timestamptz
);
insert into core.data_change_state (id) values (1) on conflict do nothing;
alter table core.data_change enable row level security;
alter table core.data_change_day enable row level security;
alter table core.data_change_state enable row level security;

-- Every change in the last p_days days, without the long lists, plus files the quality checks are holding back
create or replace function public.mm_data_changes(p_days integer default 60) returns jsonb
language sql stable security definer set search_path = core, public as $$
    select jsonb_build_object(
        'last_checked', (select last_checked from core.data_change_state where id = 1),
        'days', (select coalesce(jsonb_agg(jsonb_build_object('day', d.day, 'updated_at', d.updated_at) order by d.day desc), '[]'::jsonb)
                 from core.data_change_day d
                 where d.day >= current_date - least(greatest(p_days, 1), 366)
                   and exists (select 1 from core.data_change c join core.metric m using (metric_key) where c.day = d.day and m.active)),
        'changes', (select coalesce(jsonb_agg(jsonb_build_object(
                        'day', c.day, 'metric_id', m.metric_id, 'name', m.name, 'unit', m.unit, 'frequency', m.frequency,
                        'growth', m.growth, 'is_flow', m.is_flow, 'source', s.name, 'level', c.level, 'kind', c.kind,
                        'latest_period', c.latest_period, 'prev_period', c.prev_period, 'new_periods', c.new_periods,
                        'new_values', c.new_values, 'revised_values', c.revised_values, 'revised_places', c.revised_places,
                        'summary', c.summary) order by c.day desc, m.name, gl.sort), '[]'::jsonb)
                    from core.data_change c join core.metric m using (metric_key) join core.source s using (source_id)
                    join core.geo_level gl on gl.code = c.level
                    where m.active and c.day >= current_date - least(greatest(p_days, 1), 366)),
        'held', (select coalesce(jsonb_agg(to_jsonb(h) order by h.fetched_at desc), '[]'::jsonb) from (
                    select distinct on (r.source_id, r.dataset) s.name as source, r.dataset, r.fetched_at,
                           r.checks -> 'hard' ->> 0 as reason
                    from core.release r join core.source s using (source_id)
                    where r.status = 'held' and not exists (
                        select 1 from core.release l where l.source_id = r.source_id and l.dataset = r.dataset
                          and l.status = 'loaded' and l.fetched_at > r.fetched_at)
                    order by r.source_id, r.dataset, r.fetched_at desc) h));
$$;

-- The long lists for one layer on one day: [{level, detail}]
create or replace function public.mm_data_change(p_day date, p_metric text) returns jsonb
language sql stable security definer set search_path = core, public as $$
    select coalesce(jsonb_agg(jsonb_build_object('level', c.level, 'detail', c.detail) order by gl.sort), '[]'::jsonb)
    from core.data_change c join core.metric m using (metric_key) join core.geo_level gl on gl.code = c.level
    where c.day = p_day and m.metric_id = p_metric and m.active;
$$;

-- Day of the newest update with changes: the app marks the Data tab until you have looked at it
create or replace function public.mm_last_data_change() returns date
language sql stable security definer set search_path = core, public as $$
    select max(c.day) from core.data_change c join core.metric m using (metric_key) where m.active;
$$;

do $$
declare f text;
begin
    foreach f in array array['mm_data_changes(integer)', 'mm_data_change(date,text)', 'mm_last_data_change()']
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
