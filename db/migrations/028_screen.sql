-- Screen tab: filter places on several layers at once, above a population floor (pipeline/scorecard.py fills these).
create table if not exists core.screen_place (
    level       text not null,
    geo_id      text not null,
    pop         double precision not null,
    pop_period  date,
    primary key (level, geo_id)
);
create table if not exists core.screen_value (
    metric_id     text not null,
    level         text not null,
    stat          text not null,              -- level, growth, per1k (as in core.peer_dist)
    years         real not null default 0,
    geo_id        text not null,
    value         double precision not null,
    end_period    date not null,
    start_period  date,
    primary key (metric_id, level, stat, years, geo_id)
);
alter table core.screen_place enable row level security;
alter table core.screen_value enable row level security;

-- p_filters: [{"metric_id", "stat", "years", "pct_min", "pct_max", "val_min", "val_max"}], every key but metric_id
-- and stat optional. Percentiles (0-100) rank each place against the places above the floor that have a value.
-- Growth uses the stored window nearest the asked one. A place must have a value for every filter to pass.
-- With no filters, returns every place above the floor (the Rankings tab uses this for its size floor).
create or replace function public.mm_screen(p_level text, p_floor double precision default 250000,
                                            p_filters jsonb default '[]'::jsonb, p_limit integer default 500)
returns jsonb
language sql stable security definer set search_path = core, public as $$
    with base as (
        select p.geo_id, p.pop from core.screen_place p
        where p.level = p_level and (p_level = 'state' or p.pop >= p_floor)
    ),
    f as (
        select i, x, x->>'metric_id' as metric_id, coalesce(x->>'stat', 'growth') as stat,
               coalesce((x->>'years')::real, 0) as years
        from jsonb_array_elements(coalesce(p_filters, '[]'::jsonb)) with ordinality as t(x, i)
    ),
    fy as (   -- the stored window nearest each filter's
        select f.i, f.x, f.metric_id, f.stat,
               (select s.years from core.screen_value s
                where s.metric_id = f.metric_id and s.level = p_level and s.stat = f.stat
                group by s.years order by abs(ln(greatest(s.years, 0.01)) - ln(greatest(f.years, 0.01))), s.years desc
                limit 1) as years
        from f
    ),
    v as (
        select fy.i, fy.x, s.geo_id, s.value, s.years, s.end_period, s.start_period,
               100 * percent_rank() over (partition by fy.i order by s.value) as pct
        from fy join core.screen_value s
          on s.metric_id = fy.metric_id and s.level = p_level and s.stat = fy.stat and s.years = fy.years
        join base b on b.geo_id = s.geo_id
    ),
    ok as (
        select v.geo_id from v
        where v.pct >= coalesce((v.x->>'pct_min')::float, 0) and v.pct <= coalesce((v.x->>'pct_max')::float, 100)
          and v.value >= coalesce((v.x->>'val_min')::float, '-infinity') and v.value <= coalesce((v.x->>'val_max')::float, 'infinity')
        group by v.geo_id
        having count(*) = (select count(*) from f)
    ),
    hits as (
        select b.geo_id, b.pop from base b
        where (select count(*) from f) = 0 or b.geo_id in (select geo_id from ok)
    )
    select jsonb_build_object(
        'level', p_level, 'floor', case when p_level = 'state' then null else p_floor end,
        'universe', (select count(*) from base),
        'matched', (select count(*) from hits),
        'filters', (select coalesce(jsonb_agg(jsonb_build_object('i', fy.i, 'metric_id', fy.metric_id, 'stat', fy.stat, 'years', fy.years,
                        'places', (select count(*) from v where v.i = fy.i),
                        'end', (select max(end_period) from v where v.i = fy.i),
                        'start', (select max(start_period) from v where v.i = fy.i)) order by fy.i), '[]'::jsonb) from fy),
        'rows', (select coalesce(jsonb_agg(r order by r.pop desc), '[]'::jsonb) from (
            select h.geo_id, split_part(h.geo_id, ':', 2) as code, g.name, h.pop,
                   (select coalesce(jsonb_agg(jsonb_build_array(round(v.value::numeric, 4), round(v.pct::numeric, 1)) order by v.i), '[]'::jsonb)
                    from v where v.geo_id = h.geo_id) as vals
            from hits h join core.geography g on g.geo_id = h.geo_id
            order by h.pop desc limit p_limit) r)
    );
$$;

do $$
begin
    revoke all on function public.mm_screen(text, double precision, jsonb, integer) from public;
    if exists (select 1 from pg_roles where rolname = 'anon') then revoke all on function public.mm_screen(text, double precision, jsonb, integer) from anon; end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then grant execute on function public.mm_screen(text, double precision, jsonb, integer) to authenticated; end if;
end $$;
