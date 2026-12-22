-- Market overview: one in-depth page per metro. The numbers come from the layers already loaded; this adds the parts
-- that aren't layers: a city and county comparison, the written story (every version kept) and the owner's own notes.
-- The story and the notes are private to the owner (core.is_owner, migration 031); everyone signed in sees the numbers.

-- Append-only: a refresh adds a version, so an older story can always be read again.
create table if not exists core.market_overview (
    overview_id bigserial primary key,
    geo_id      text not null references core.geography (geo_id),
    doc         jsonb not null,                       -- shape: web/src/overviewData.ts (OverviewDoc)
    origin      text not null check (origin in ('repo', 'app')),  -- overviews/*.json, or written in the app
    sha256      text,                                 -- repo files only: load each version of a file once
    created_at  timestamptz not null default now(),
    created_by  text,
    unique (geo_id, sha256)
);
create index if not exists market_overview_latest on core.market_overview (geo_id, overview_id desc);
alter table core.market_overview enable row level security;

create table if not exists core.market_note (
    note_id    bigserial primary key,
    geo_id     text not null references core.geography (geo_id),
    body       text not null check (length(body) between 1 and 4000),
    created_at timestamptz not null default now(),
    created_by text
);
create index if not exists market_note_geo on core.market_note (geo_id, note_id desc);
alter table core.market_note enable row level security;

-- The metro's member counties (in Virginia, cities), each layer's newest value and its value a year earlier:
-- [{geo_id, name, vals: {metric_id: [period, value, value_a_year_earlier]}}]
create or replace function public.mm_metro_counties(p_geo_id text, p_metrics text[]) returns jsonb
language sql stable security definer set search_path = core, public as $$
    with places as (
        select g.geo_key, g.geo_id, g.name
        from core.geo_crosswalk x join core.geography g on g.geo_id = x.from_geo
        where x.to_geo = p_geo_id and x.method = 'membership'
    ),
    pts as (
        select distinct on (o.metric_key, o.geo_key, o.period) o.geo_key, m.metric_id, o.period, o.value
        from places p
        cross join (select metric_key, metric_id from core.metric where metric_id = any (p_metrics[1:20]) and active) m
        join core.observation o on o.metric_key = m.metric_key and o.geo_key = p.geo_key
        join core.release r using (release_id)
        where r.status = 'loaded' and o.value is not null and o.period > current_date - interval '6 years'
        order by o.metric_key, o.geo_key, o.period, o.release_id desc
    ),
    newest as (select distinct on (geo_key, metric_id) * from pts order by geo_key, metric_id, period desc),
    vals as (
        select n.geo_key, jsonb_object_agg(n.metric_id, jsonb_build_array(n.period, n.value, y.value)) vals
        from newest n
        left join pts y on y.geo_key = n.geo_key and y.metric_id = n.metric_id
                       and y.period = (n.period - interval '1 year')::date
        group by n.geo_key
    )
    select coalesce(jsonb_agg(jsonb_build_object('geo_id', p.geo_id, 'name', p.name, 'vals', coalesce(v.vals, '{}'::jsonb))
                              order by (v.vals -> 'pop_total' ->> 1)::double precision desc nulls last, p.name), '[]'::jsonb)
    from places p left join vals v using (geo_key);
$$;

-- The newest story (or the version asked for), the list of versions, and the notes. Owner only.
create or replace function public.mm_market_overview(p_geo_id text, p_version bigint default null) returns jsonb
language plpgsql stable security definer set search_path = core, public as $$
begin
    if not core.is_owner() then return jsonb_build_object('private', true, 'story', null, 'versions', '[]'::jsonb, 'notes', '[]'::jsonb); end if;
    return jsonb_build_object(
        'private', false,
        'story', (select jsonb_build_object('id', overview_id, 'origin', origin, 'saved_at', created_at, 'doc', doc)
                  from core.market_overview
                  where geo_id = p_geo_id and (p_version is null or overview_id = p_version)
                  order by overview_id desc limit 1),
        'versions', (select coalesce(jsonb_agg(jsonb_build_object('id', overview_id, 'origin', origin, 'written_at', doc ->> 'written_at')
                                               order by overview_id desc), '[]'::jsonb)
                     from core.market_overview where geo_id = p_geo_id),
        'notes', (select coalesce(jsonb_agg(jsonb_build_object('id', note_id, 'body', body, 'created_at', created_at)
                                            order by note_id desc), '[]'::jsonb)
                  from core.market_note where geo_id = p_geo_id));
end $$;

create or replace function public.mm_market_overview_save(p_geo_id text, p_doc jsonb) returns jsonb
language plpgsql security definer set search_path = core, public as $$
declare v_id bigint;
begin
    if not core.is_owner() then raise exception 'Market stories are private to the owner of this Overlay'; end if;
    if not exists (select 1 from core.geography where geo_id = p_geo_id and level = 'cbsa') then
        raise exception 'No metro %', p_geo_id;
    end if;
    if coalesce(p_doc ->> 'headline', '') = '' or jsonb_typeof(p_doc -> 'sections') is distinct from 'array'
       or jsonb_typeof(p_doc -> 'sources') is distinct from 'array' or p_doc ->> 'geo_id' is distinct from p_geo_id then
        raise exception 'The story is incomplete';
    end if;
    if pg_column_size(p_doc) > 500000 then raise exception 'The story is too long to save'; end if;
    insert into core.market_overview (geo_id, doc, origin, created_by)
    values (p_geo_id, p_doc, 'app', nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'email')
    returning overview_id into v_id;
    return jsonb_build_object('id', v_id);
end $$;

create or replace function public.mm_market_note_save(p_geo_id text, p_body text) returns jsonb
language plpgsql security definer set search_path = core, public as $$
declare r core.market_note;
begin
    if not core.is_owner() then raise exception 'Notes are private to the owner of this Overlay'; end if;
    insert into core.market_note (geo_id, body, created_by)
    values (p_geo_id, btrim(p_body), nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'email')
    returning * into r;
    return jsonb_build_object('id', r.note_id, 'body', r.body, 'created_at', r.created_at);
end $$;

create or replace function public.mm_market_note_delete(p_id bigint) returns void
language plpgsql security definer set search_path = core, public as $$
begin
    if not core.is_owner() then raise exception 'Notes are private to the owner of this Overlay'; end if;
    delete from core.market_note where note_id = p_id;
end $$;

do $$ declare f text; begin
    foreach f in array array['mm_metro_counties(text, text[])', 'mm_market_overview(text, bigint)',
                             'mm_market_overview_save(text, jsonb)', 'mm_market_note_save(text, text)', 'mm_market_note_delete(bigint)']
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
