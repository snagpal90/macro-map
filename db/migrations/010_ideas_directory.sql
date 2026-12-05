-- Ideas tab (future layers and work in progress) and the Data directory tab.

alter table core.source add column if not exists lag text;

-- Ideas: editable in the app. Entries with a key also live in registry/ideas.yaml; the nightly sync adds new
-- ones and updates an entry only when its YAML text changed, so edits made in the app stick until then.
create table if not exists core.idea (
    id          bigserial primary key,
    key         text unique,
    title       text not null,
    status      text not null default 'idea' check (status in ('idea', 'scoping', 'in_progress', 'live', 'parked')),
    category    text,
    notes       text,
    link        text,
    sort        int not null default 0,
    yaml_hash   text,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    updated_by  text
);
alter table core.idea enable row level security;

create or replace function public.mm_ideas() returns jsonb
language sql stable security definer set search_path = core, public as $$
    select coalesce(jsonb_agg(to_jsonb(i) - 'yaml_hash' order by i.sort, i.updated_at desc), '[]'::jsonb)
    from core.idea i;
$$;

-- Create (no id) or update (id) one idea; returns the saved row
create or replace function public.mm_idea_save(p jsonb) returns jsonb
language plpgsql security definer set search_path = core, public as $$
declare r core.idea;
declare who text := coalesce(nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'email', 'app');
begin
    if coalesce(trim(p ->> 'title'), '') = '' then
        raise exception 'An idea needs a title';
    end if;
    if p ? 'id' and (p ->> 'id') is not null then
        update core.idea set title = trim(p ->> 'title'), status = coalesce(p ->> 'status', status),
               category = nullif(trim(p ->> 'category'), ''), notes = nullif(p ->> 'notes', ''),
               link = nullif(trim(p ->> 'link'), ''), updated_at = now(), updated_by = who
        where id = (p ->> 'id')::bigint returning * into r;
    else
        insert into core.idea (title, status, category, notes, link, sort, updated_by)
        values (trim(p ->> 'title'), coalesce(p ->> 'status', 'idea'), nullif(trim(p ->> 'category'), ''),
                nullif(p ->> 'notes', ''), nullif(trim(p ->> 'link'), ''), 100, who)
        returning * into r;
    end if;
    return to_jsonb(r) - 'yaml_hash';
end $$;

create or replace function public.mm_idea_delete(p_id bigint) returns void
language sql security definer set search_path = core, public as $$
    delete from core.idea where id = p_id;
$$;

-- Data directory: every active layer with its source, coverage span by geography and freshness
create or replace function public.mm_directory() returns jsonb
language sql stable security definer set search_path = core, public as $$
    select coalesce(jsonb_agg(x order by x.name), '[]'::jsonb) from (
        select m.metric_id, m.name, m.description, m.unit, m.role, m.frequency, m.growth, m.is_flow,
               m.config ->> 'status' as status,
               s.name as source, s.agency, s.homepage as source_url, s.lag,
               (select max(r.fetched_at) from core.release r where r.source_id = s.source_id and r.status = 'loaded') as last_loaded,
               (select jsonb_object_agg(c.level, jsonb_build_object('first', c.first, 'last', c.last, 'periods', c.n, 'places', c.places))
                  from (select level, min(period) as first, max(period) as last, count(*) as n, max(places) as places
                        from core.metric_coverage cc where cc.metric_key = m.metric_key group by level) c) as coverage
        from core.metric m join core.source s using (source_id)
        where m.active
    ) x;
$$;

do $$
declare f text;
begin
    foreach f in array array['mm_ideas()', 'mm_idea_save(jsonb)', 'mm_idea_delete(bigint)', 'mm_directory()']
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
