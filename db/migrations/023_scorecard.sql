-- Place panel scorecard: where peers' values fall for each layer, level and statistic (pipeline/scorecard.py).
-- q holds 101 quantiles (0th to 100th percentile); the app reads a place's percentile off them.
create table if not exists core.peer_dist (
    metric_id     text not null,
    level         text not null,              -- state, cbsa, county
    stat          text not null,              -- level, growth, per1k
    years         real not null default 0,    -- growth window in years; 0 for level and per1k
    end_period    date not null,
    start_period  date,
    peers         integer not null,
    q             double precision[] not null,
    updated_at    timestamptz not null default now(),
    primary key (metric_id, level, stat, years)
);
alter table core.peer_dist enable row level security;

-- Every layer's distributions for one level, with the growth window nearest p_years for each layer.
create or replace function public.mm_peer_dist(p_level text, p_years real default 5) returns jsonb
language sql stable security definer set search_path = core, public as $$
    select jsonb_build_object(
        'level', p_level,
        'floor', case when p_level = 'state' then null else 250000 end,
        'layers', coalesce(jsonb_object_agg(metric_id, d), '{}'::jsonb))
    from (
        select metric_id, jsonb_agg(jsonb_build_object('stat', stat, 'years', years, 'end', end_period,
                                    'start', start_period, 'peers', peers, 'q', q)) d
        from (
            select * from core.peer_dist where level = p_level and stat <> 'growth'
            union all
            (select distinct on (metric_id) * from core.peer_dist
             where level = p_level and stat = 'growth'
             order by metric_id, abs(ln(greatest(years, 0.01)) - ln(greatest(p_years, 0.01))), years desc)
        ) x
        group by metric_id
    ) y;
$$;
revoke all on function public.mm_peer_dist(text, real) from public;
do $$ begin
    if exists (select 1 from pg_roles where rolname = 'anon') then revoke all on function public.mm_peer_dist(text, real) from anon; end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then grant execute on function public.mm_peer_dist(text, real) to authenticated; end if;
end $$;
