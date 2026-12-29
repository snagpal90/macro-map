-- Get ready for moving PostGIS out of the public schema (Supabase warning "Table publicly accessible").
--
-- 001 installed PostGIS into public, which Supabase serves over its API. That puts PostGIS's own lookup table of
-- map projections, public.spatial_ref_sys, within reach of anyone with the app's publishable key. The table belongs to
-- Supabase's admin role, so a migration can neither switch on row-level security nor revoke the grants; the
-- fix is for Supabase Support to move the extension to the "extensions" schema, which the API does not serve.
--
-- The app's functions pin their search_path to "core, public", so without this they would stop finding PostGIS
-- (st_intersects, st_xmin, ...) the moment it moves. Adding "extensions" changes nothing until then.
-- New functions should use: set search_path = core, public, extensions
create schema if not exists extensions;

do $$ declare f regprocedure; begin
    for f in
        select p.oid::regprocedure
        from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where n.nspname in ('core', 'public')
          and 'search_path=core, public' = any (p.proconfig)
          and not exists (select 1 from pg_depend d
                          where d.classid = 'pg_proc'::regclass and d.objid = p.oid and d.deptype = 'e')
    loop
        execute format('alter function %s set search_path = core, public, extensions', f);
    end loop;
end $$;
