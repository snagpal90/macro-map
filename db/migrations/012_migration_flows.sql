-- County-to-county migration pairs (IRS), newest few years, for the "where from / where to" view.
create table if not exists core.migration_flow (
    year      smallint not null,
    from_geo  text not null,
    to_geo    text not null,
    people    integer not null,
    agi       bigint,
    primary key (year, to_geo, from_geo)
);
create index if not exists migration_flow_from_idx on core.migration_flow (year, from_geo);
alter table core.migration_flow enable row level security;

-- For one county: years available, top origins and destinations, and net people with every other county
create or replace function public.mm_flows(p_geo_id text, p_year int default null) returns jsonb
language sql stable security definer set search_path = core, public as $$
    with y as (
        select coalesce(p_year, (select max(year) from core.migration_flow)) as year
    ),
    ins as (
        select f.from_geo as geo_id, f.people, f.agi from core.migration_flow f, y
        where f.year = y.year and f.to_geo = p_geo_id
    ),
    outs as (
        select f.to_geo as geo_id, f.people, f.agi from core.migration_flow f, y
        where f.year = y.year and f.from_geo = p_geo_id
    ),
    net as (
        select coalesce(i.geo_id, o.geo_id) as geo_id,
               coalesce(i.people, 0) - coalesce(o.people, 0) as people,
               coalesce(i.people, 0) as people_in, coalesce(o.people, 0) as people_out,
               coalesce(i.agi, 0) - coalesce(o.agi, 0) as agi
        from ins i full join outs o using (geo_id)
    )
    select jsonb_build_object(
        'geo_id', p_geo_id,
        'year', (select year from y),
        'years', (select coalesce(jsonb_agg(distinct year order by year), '[]'::jsonb) from core.migration_flow),
        'from', (select coalesce(jsonb_agg(jsonb_build_object('geo_id', x.geo_id, 'name', g.name, 'people', x.people, 'agi', x.agi)
                                           order by x.people desc), '[]'::jsonb)
                 from (select * from ins order by people desc limit 12) x join core.geography g using (geo_id)),
        'to', (select coalesce(jsonb_agg(jsonb_build_object('geo_id', x.geo_id, 'name', g.name, 'people', x.people, 'agi', x.agi)
                                         order by x.people desc), '[]'::jsonb)
               from (select * from outs order by people desc limit 12) x join core.geography g using (geo_id)),
        'net', (select coalesce(jsonb_object_agg(split_part(geo_id, ':', 2), people), '{}'::jsonb) from net),
        'total_in', (select coalesce(sum(people), 0) from ins),
        'total_out', (select coalesce(sum(people), 0) from outs)
    );
$$;
revoke all on function public.mm_flows(text, int) from public;
do $$ begin
    if exists (select 1 from pg_roles where rolname = 'anon') then revoke all on function public.mm_flows(text, int) from anon; end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then grant execute on function public.mm_flows(text, int) to authenticated; end if;
end $$;
