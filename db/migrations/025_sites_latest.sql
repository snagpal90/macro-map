-- Sites fixes.
-- 1) Ring statistics use each tract's latest value instead of only the newest period overall, so a state that
--    hasn't posted the newest LODES year (lodes loader loads its latest earlier year) still counts. Each ring value
--    now carries "oldest": the earliest of those latest periods, so the sheet can say when some tracts lag.
-- 2) Sources with no metrics (Overture places) are judged fresh by their last loaded release, not metric coverage.

create or replace view core.source_freshness as
select s.source_id, s.name, s.stale_after_days, x.latest_period,
       (current_date - x.latest_period) as age_days,
       (s.stale_after_days is not null and (x.latest_period is null or current_date - x.latest_period > s.stale_after_days)) as stale
from core.source s
cross join lateral (
    select case when count(m.metric_key) = 0
                then (select max(r.fetched_at)::date from core.release r where r.source_id = s.source_id and r.status = 'loaded')
                else max(c.period) end as latest_period
    from core.metric m
    left join core.metric_coverage c on c.metric_key = m.metric_key
    where m.source_id = s.source_id and m.active
) x;

create or replace function public.mm_site(p_lat double precision, p_lon double precision, p_tract text default null)
returns jsonb
language plpgsql stable security definer set search_path = core, public as $$
declare
    ptg geometry;
    box geometry;     -- a square a little over 10 miles each way, for index lookups before exact distances
    v_tract text; v_county text; v_cbsa text; v_state text;
    v_rings jsonb; v_counts jsonb; v_near jsonb; v_periods jsonb;
    additive constant text[] := array['acs_pop', 'lodes_jobs', 'lodes_office_jobs'];
    ring_metrics constant text[] := array['acs_pop', 'lodes_jobs', 'lodes_office_jobs', 'acs_median_hh_income',
        'acs_median_gross_rent', 'acs_median_home_value', 'acs_renter_share', 'acs_bachelors_plus_pct',
        'acs_median_age', 'acs_hh_income_100k_plus_pct'];
begin
    if p_lat is null or p_lon is null or abs(p_lat) > 90 or abs(p_lon) > 180 then
        raise exception 'bad coordinates';
    end if;
    ptg := st_setsrid(st_makepoint(p_lon, p_lat), 4326);
    box := st_expand(ptg, 16200.0 / (111320.0 * greatest(cos(radians(p_lat)), 0.05)));

    -- where the point sits: the geocoder's tract when it gives one, else the nearest tract centre
    if p_tract ~ '^\d{11}$' and exists (select 1 from core.geography where geo_id = 'tract:' || p_tract) then
        v_tract := 'tract:' || p_tract;
    else
        select geo_id into v_tract from (
            select geo_id, centroid from core.geography
            where level = 'tract' and centroid is not null
            order by centroid <-> ptg limit 20) c
        order by st_distancesphere(centroid, ptg) limit 1;
    end if;
    select geo_id into v_county from core.geography
    where level = 'county' and geom is not null and st_intersects(geom, ptg) limit 1;
    if v_county is null and v_tract is not null then
        v_county := 'county:' || substr(split_part(v_tract, ':', 2), 1, 5);
    end if;
    select to_geo into v_cbsa from core.geo_crosswalk where from_geo = v_county and method = 'membership' limit 1;
    v_state := 'state:' || substr(split_part(v_county, ':', 2), 1, 2);

    -- Ring statistics. Tracts count when their centre is inside the ring. Counts (people, jobs) are summed;
    -- medians and shares are averaged with each tract's population as the weight (an approximation of the
    -- ring's true median). Change compares the same tracts in the first and latest periods loaded.
    with t as (
        select geo_key, mi from (
            select g.geo_key, st_distancesphere(g.centroid, ptg) / 1609.344 as mi
            from core.geography g
            where g.level = 'tract' and g.centroid && box) d
        where mi <= 10
    ),
    mk as (
        select m.metric_key, m.metric_id,
               (select max(period) from core.metric_coverage c where c.metric_key = m.metric_key and c.level = 'tract') as p1,
               (select min(period) from core.metric_coverage c where c.metric_key = m.metric_key and c.level = 'tract') as p0
        from core.metric m where m.metric_id = any(ring_metrics)
    ),
    v as (
        select distinct on (o.metric_key, o.geo_key, o.period) o.metric_key, o.geo_key, o.period, o.value
        from core.observation o
        join mk on mk.metric_key = o.metric_key and o.period between mk.p0 and mk.p1
        join core.release r on r.release_id = o.release_id and r.status = 'loaded'
        where o.geo_key in (select geo_key from t) and o.value is not null
        order by o.metric_key, o.geo_key, o.period, o.release_id desc
    ),
    -- each tract's latest value (a state that hasn't posted the newest year yet uses its latest earlier year),
    -- and its value in the first period, used for change only when the tract also has a later value
    pv as (
        select metric_id, geo_key, v1, d1, case when d1 > p0 then v0 end as v0
        from (
            select mk.metric_id, v.geo_key, mk.p0, max(v.period) as d1,
                   (array_agg(v.value order by v.period desc))[1] as v1,
                   max(v.value) filter (where v.period = mk.p0) as v0
            from v join mk using (metric_key) group by 1, 2, 3) q
    ),
    r as (select unnest(array[3, 5, 10]) as miles),
    agg as (
        select r.miles, pv.metric_id,
               count(pv.v1) as tracts, min(pv.d1) as oldest,
               case when pv.metric_id = any(additive) then sum(pv.v1)
                    else sum(pv.v1 * w.v1) filter (where w.v1 > 0)
                         / nullif(sum(w.v1) filter (where w.v1 > 0 and pv.v1 is not null), 0) end as latest,
               case when pv.metric_id = any(additive) then sum(pv.v1) filter (where pv.v0 is not null) end as same1,
               case when pv.metric_id = any(additive) then sum(pv.v0) filter (where pv.v1 is not null) end as same0
        from r
        join t on t.mi <= r.miles
        join pv on pv.geo_key = t.geo_key
        left join pv w on w.geo_key = pv.geo_key and w.metric_id = 'acs_pop'
        group by 1, 2
    )
    select coalesce(jsonb_agg(jsonb_build_object(
               'miles', x.miles,
               'tracts', (select count(*) from t where t.mi <= x.miles),
               'values', x.vals) order by x.miles), '[]'::jsonb)
    into v_rings
    from (
        select miles, jsonb_object_agg(metric_id, jsonb_build_object('value', latest, 'tracts', tracts, 'oldest', oldest,
                   'same_start', same0, 'same_end', same1)) as vals
        from agg group by miles
    ) x;

    select coalesce(jsonb_object_agg(metric_id, jsonb_build_object('start', p0, 'end', p1)), '{}'::jsonb)
    into v_periods
    from (select m.metric_id,
                 (select min(period) from core.metric_coverage c where c.metric_key = m.metric_key and c.level = 'tract') p0,
                 (select max(period) from core.metric_coverage c where c.metric_key = m.metric_key and c.level = 'tract') p1
          from core.metric m where m.metric_id = any(ring_metrics)) y;

    -- Points of interest within 10 miles: counts per ring, and the nearest few by name
    with p as (
        select cat, flag, st_distancesphere(geom, ptg) / 1609.344 as mi from core.poi where geom && box
    )
    select coalesce(jsonb_agg(jsonb_build_array(cat, flag, n3, n5, n10)), '[]'::jsonb) into v_counts
    from (select cat, flag, count(*) filter (where mi <= 3) n3, count(*) filter (where mi <= 5) n5, count(*) n10
          from p where mi <= 10 group by 1, 2) c;

    with p as (
        select cat, flag, name, st_y(geom) as lat, st_x(geom) as lon, st_distancesphere(geom, ptg) / 1609.344 as mi
        from core.poi
        where geom && box and cat not in ('dining', 'coffee') and name is not null
          and not (cat = 'grocery' and flag is null)
    ),
    ranked as (
        select p.*, row_number() over (
                   partition by cat, case when cat in ('bigbox', 'school') then flag else '' end
                   order by mi) as rn
        from p where mi <= 10
    )
    select coalesce(jsonb_agg(jsonb_build_object('cat', cat, 'flag', flag, 'name', name, 'lat', round(lat::numeric, 5),
               'lon', round(lon::numeric, 5), 'mi', round(mi::numeric, 2)) order by cat, mi), '[]'::jsonb)
    into v_near
    from ranked
    where rn <= case when cat = 'bigbox' then 1 when cat = 'school' then 3 when cat = 'grocery' then 8 else 6 end;

    return jsonb_build_object(
        'lat', p_lat, 'lon', p_lon,
        'tract', v_tract, 'county', v_county, 'cbsa', v_cbsa, 'state', v_state,
        'names', (select coalesce(jsonb_object_agg(geo_id, name), '{}'::jsonb) from core.geography
                  where geo_id in (v_tract, v_county, v_cbsa, v_state)),
        'rings', v_rings,
        'ring_periods', v_periods,
        'poi_counts', v_counts,
        'poi_near', v_near,
        'poi_release', (select max(dataset) from core.release where source_id = 'overture_places' and status = 'loaded'));
end $$;
revoke all on function public.mm_site(double precision, double precision, text) from public;
do $$ begin
    if exists (select 1 from pg_roles where rolname = 'anon') then
        revoke all on function public.mm_site(double precision, double precision, text) from anon;
    end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then
        grant execute on function public.mm_site(double precision, double precision, text) to authenticated;
    end if;
end $$;
