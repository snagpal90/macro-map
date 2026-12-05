-- County-to-metro membership from the boundary shapes, used when the Census list hasn't populated it.
-- A county belongs to the metro whose shape contains a point inside the county.
create or replace function core.ensure_membership() returns integer
language plpgsql as $$
declare n integer;
begin
    select count(*) into n from core.geo_crosswalk where method = 'membership';
    if n > 0 then
        return n;
    end if;
    insert into core.geo_crosswalk (from_geo, to_geo, weight, method)
    select c.geo_id, m.geo_id, 1.0, 'membership'
    from core.geography c
    join core.geography m on m.level = 'cbsa' and m.geom is not null
         and st_intersects(m.geom, st_pointonsurface(c.geom))
    where c.level = 'county' and c.geom is not null
    on conflict do nothing;
    get diagnostics n = row_count;
    return n;
end $$;
