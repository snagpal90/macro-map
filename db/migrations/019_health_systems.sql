-- Acute care hospitals (newest CMS Provider of Services snapshot) and the health system each belongs to (AHRQ
-- Compendium of U.S. Health Systems), for the place panel's "Health systems here" list.
create table if not exists core.hc_hospital (
    ccn        text primary key,
    name       text,
    county_geo text,
    beds       integer,
    period     date
);
create index if not exists hc_hospital_county_idx on core.hc_hospital (county_geo);
create table if not exists core.hc_system_link (
    ccn          text primary key,
    system_id    text,
    system_name  text,
    year         smallint
);
alter table core.hc_hospital enable row level security;
alter table core.hc_system_link enable row level security;

-- For a county, metro, state or the nation: the largest health systems by acute beds, and the biggest hospitals
create or replace function public.mm_health(p_geo_id text) returns jsonb
language sql stable security definer set search_path = core, public as $$
    with area as (
        select case split_part(p_geo_id, ':', 1)
                   when 'county' then array[p_geo_id]
                   when 'cbsa' then (select array_agg(from_geo) from core.geo_crosswalk where to_geo = p_geo_id and method = 'membership')
                   when 'state' then (select array_agg(geo_id) from core.geography
                                      where level = 'county' and state_fips = split_part(p_geo_id, ':', 2))
                   else null end as counties
    ),
    h as (
        select h.*, coalesce(l.system_name, 'Independent / not in a system') as system_name, l.system_id
        from core.hc_hospital h left join core.hc_system_link l using (ccn), area a
        where split_part(p_geo_id, ':', 1) = 'nation' or h.county_geo = any(a.counties)
    ),
    s as (
        select system_name, system_id is null as independent, count(*) as hospitals, sum(coalesce(beds, 0)) as beds
        from h group by 1, 2
    )
    select jsonb_build_object(
        'geo_id', p_geo_id,
        'period', (select max(period) from h),
        'systems_year', (select max(year) from core.hc_system_link),
        'hospitals', (select count(*) from h),
        'beds', (select coalesce(sum(beds), 0) from h),
        'systems', (select coalesce(jsonb_agg(jsonb_build_object('name', system_name, 'hospitals', hospitals, 'beds', beds,
                                                                 'independent', independent) order by beds desc), '[]'::jsonb)
                    from (select * from s order by beds desc limit 8) q),
        'largest', (select coalesce(jsonb_agg(jsonb_build_object('name', name, 'beds', beds, 'system', system_name)
                                              order by beds desc nulls last), '[]'::jsonb)
                    from (select * from h order by beds desc nulls last limit 6) q)
    );
$$;
revoke all on function public.mm_health(text) from public;
do $$ begin
    if exists (select 1 from pg_roles where rolname = 'anon') then revoke all on function public.mm_health(text) from anon; end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then grant execute on function public.mm_health(text) to authenticated; end if;
end $$;
