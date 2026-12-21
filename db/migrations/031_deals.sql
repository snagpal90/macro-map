-- Deals: a private record of every deal screened (one row per OM), linked to the Sites market sheet by location,
-- plus an owner lock. Sites and Deals are visible only to the app's owner; other signed-in users keep the rest of
-- Overlay. OMs usually carry confidentiality terms, so deal files never go in git: they live in R2 under deals/
-- and are served only through web/functions/api/deal-file.ts after the same owner check.

-- The owner. Seeded once with the oldest account in Supabase Auth (the account that set the app up); change it
-- with: insert into core.app_owner (user_id) values ('<auth user id>');
create table if not exists core.app_owner (
    user_id  uuid primary key,
    added_at timestamptz not null default now()
);
alter table core.app_owner enable row level security;
do $$ begin
    if to_regclass('auth.users') is not null and not exists (select 1 from core.app_owner) then
        execute 'insert into core.app_owner (user_id) select id from auth.users order by created_at limit 1';
    end if;
end $$;

-- True when the signed-in user (the "sub" of the request's JWT, as Supabase passes it) is an owner.
create or replace function core.is_owner() returns boolean
language sql stable security definer set search_path = core, public as $$
    select exists (select 1 from core.app_owner
                   where user_id::text = nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub');
$$;
revoke all on function core.is_owner() from public;

create or replace function public.mm_whoami() returns jsonb
language sql stable security definer set search_path = core, public as $$
    select jsonb_build_object('owner', core.is_owner());
$$;

-- Sites: the unguarded body moves out of reach of the app; public.mm_site becomes an owner-only wrapper.
do $$ begin
    if to_regprocedure('core.site_unguarded(double precision, double precision, text)') is null then
        alter function public.mm_site(double precision, double precision, text) rename to site_unguarded;
        alter function public.site_unguarded(double precision, double precision, text) set schema core;
    end if;
end $$;
revoke all on function core.site_unguarded(double precision, double precision, text) from public;
do $$ begin
    if exists (select 1 from pg_roles where rolname = 'authenticated') then
        revoke all on function core.site_unguarded(double precision, double precision, text) from authenticated;
    end if;
    if exists (select 1 from pg_roles where rolname = 'anon') then
        revoke all on function core.site_unguarded(double precision, double precision, text) from anon;
    end if;
end $$;

create or replace function public.mm_site(p_lat double precision, p_lon double precision, p_tract text default null)
returns jsonb
language plpgsql stable security definer set search_path = core, public as $$
begin
    if not core.is_owner() then
        raise exception 'Sites is private to the owner of this Overlay';
    end if;
    return core.site_unguarded(p_lat, p_lon, p_tract);
end $$;

-- One row per deal screened. Field names match the deal.json packet (deals/SUBMIT-INTERFACE.md).
create table if not exists core.deal (
    deal_id         bigserial primary key,
    slug            text unique,                  -- packet id; a resubmitted packet updates its deal
    name            text not null,
    address         text,
    city            text,
    state           text,
    lat             double precision,
    lon             double precision,
    tract           text,                         -- 11-digit census tract from the geocoder, if known
    asset_type      text not null default 'retail',  -- free text: multifamily, retail, industrial, cell tower, ...
    subtype         text,
    status          text not null default 'screening'
                    check (status in ('screening', 'underwritten', 'pursue', 'offer', 'under contract', 'closed', 'pass', 'dead')),
    asking_price    numeric,
    our_price       numeric,                      -- what we'd pay
    size            numeric,
    size_unit       text default 'sf',            -- sf, units, towers, acres, keys
    year_built      integer,
    occupancy       numeric,                      -- fraction
    noi_inplace     numeric,                      -- broker's Year 1 NOI
    our_noi         numeric,                      -- our Year 1 NOI
    broker_cap      numeric,
    our_cap         numeric,
    exit_cap        numeric,
    levered_irr     numeric,
    unlevered_irr   numeric,
    equity_multiple numeric,
    dscr_year1      numeric,
    walt_years      numeric,
    anchors         text,
    broker          text,
    received        date,
    reviewed_on     date,                         -- when the owner reviewed the underwriting
    decision        text check (decision in ('pass', 'pursue', 'watch')),
    decision_reason text,
    memo_url        text,
    model_url       text,
    notes           text,
    data            jsonb not null default '{}'::jsonb,   -- type-specific detail from the packet
    files           jsonb not null default '[]'::jsonb,   -- [{name, key, size, added}] in R2 under deals/<deal_id>/
    created_at      timestamptz not null default now(),
    updated_at      timestamptz not null default now(),
    updated_by      text
);
alter table core.deal enable row level security;
create index if not exists deal_status_idx on core.deal (status);

-- Every change keeps the previous row.
create table if not exists core.deal_version (
    deal_id    bigint not null,
    saved_at   timestamptz not null default now(),
    row        jsonb not null
);
create index if not exists deal_version_idx on core.deal_version (deal_id, saved_at);
alter table core.deal_version enable row level security;
create or replace function core.deal_keep_version() returns trigger language plpgsql as $$
begin
    insert into core.deal_version (deal_id, row) values (old.deal_id, to_jsonb(old));
    return null;
end $$;
drop trigger if exists deal_keep_version on core.deal;
create trigger deal_keep_version after update or delete on core.deal for each row execute function core.deal_keep_version();

create or replace function public.mm_deals() returns jsonb
language plpgsql stable security definer set search_path = core, public as $$
begin
    if not core.is_owner() then raise exception 'Deals are private to the owner of this Overlay'; end if;
    return (select coalesce(jsonb_agg(to_jsonb(d) - 'data' order by d.updated_at desc), '[]'::jsonb) from core.deal d);
end $$;

create or replace function public.mm_deal(p_id bigint) returns jsonb
language plpgsql stable security definer set search_path = core, public as $$
begin
    if not core.is_owner() then raise exception 'Deals are private to the owner of this Overlay'; end if;
    return (select to_jsonb(d) || jsonb_build_object('versions',
                   (select count(*) from core.deal_version v where v.deal_id = d.deal_id))
            from core.deal d where d.deal_id = p_id);
end $$;

-- Save without the owner check: used by mm_deal_save and by the deals.yml loader (which connects as the database owner).
create or replace function core.deal_upsert(p jsonb, who text) returns core.deal
language plpgsql security definer set search_path = core, public as $$
declare
    r core.deal;
    q jsonb := p - 'files' - 'created_at' - 'updated_at' - 'updated_by' - 'versions';
    cols text;
begin
    if (q ->> 'deal_id') is null and nullif(trim(q ->> 'slug'), '') is not null then
        q := q || coalesce((select jsonb_build_object('deal_id', deal_id) from core.deal where slug = trim(q ->> 'slug')), '{}');
    end if;
    if (q ->> 'deal_id') is not null then
        select * into r from core.deal where deal_id = (q ->> 'deal_id')::bigint for update;
        if not found then raise exception 'No deal %', q ->> 'deal_id'; end if;
    else
        r := jsonb_populate_record(null::core.deal, '{"asset_type": "retail", "status": "screening", "size_unit": "sf", "data": {}, "files": []}');
    end if;
    r := jsonb_populate_record(r, q - 'deal_id');
    r.name := trim(r.name);
    r.slug := nullif(trim(r.slug), '');
    if coalesce(r.name, '') = '' then raise exception 'A deal needs a name'; end if;
    r.data := coalesce(r.data, '{}');
    r.files := coalesce(r.files, '[]');
    r.updated_at := now();
    r.updated_by := who;
    if r.deal_id is null then
        r.deal_id := nextval(pg_get_serial_sequence('core.deal', 'deal_id'));
        r.created_at := now();
        insert into core.deal select (r).*;
    else
        -- update every column from the merged record
        select string_agg(format('%I = ($1).%I', attname, attname), ', ') into cols
        from pg_attribute where attrelid = 'core.deal'::regclass and attnum > 0 and not attisdropped
          and attname not in ('deal_id', 'created_at');
        execute format('update core.deal set %s where deal_id = ($1).deal_id', cols) using r;
    end if;
    select * into r from core.deal where deal_id = r.deal_id;
    return r;
end $$;
revoke all on function core.deal_upsert(jsonb, text) from public;

-- Create (no deal_id or unknown slug) or update (deal_id, or a slug already saved). Only the keys present change.
create or replace function public.mm_deal_save(p jsonb) returns jsonb
language plpgsql security definer set search_path = core, public as $$
begin
    if not core.is_owner() then raise exception 'Deals are private to the owner of this Overlay'; end if;
    return to_jsonb(core.deal_upsert(p, coalesce(nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'email', 'app')));
end $$;

-- Returns the R2 keys of the deal's files, so the app can remove them too.
create or replace function public.mm_deal_delete(p_id bigint) returns jsonb
language plpgsql security definer set search_path = core, public as $$
declare f jsonb;
begin
    if not core.is_owner() then raise exception 'Deals are private to the owner of this Overlay'; end if;
    delete from core.deal where deal_id = p_id returning files into f;
    return coalesce((select jsonb_agg(x ->> 'key') from jsonb_array_elements(f) x), '[]'::jsonb);
end $$;

-- Called by api/deal-file.ts after it stores or removes an object in R2.
create or replace function public.mm_deal_file(p_id bigint, p_file jsonb, p_remove boolean default false) returns jsonb
language plpgsql security definer set search_path = core, public as $$
declare r core.deal;
begin
    if not core.is_owner() then raise exception 'Deals are private to the owner of this Overlay'; end if;
    if coalesce(p_file ->> 'key', '') !~ ('^deals/' || p_id || '/') then raise exception 'bad file key'; end if;
    update core.deal set
        files = case when p_remove
                     then coalesce((select jsonb_agg(x) from jsonb_array_elements(files) x where x ->> 'key' <> p_file ->> 'key'), '[]'::jsonb)
                     else files || jsonb_build_array(p_file) end,
        updated_at = now()
    where deal_id = p_id returning * into r;
    if not found then raise exception 'No deal %', p_id; end if;
    return r.files;
end $$;

do $$ declare f text; begin
    foreach f in array array['mm_whoami()', 'mm_site(double precision, double precision, text)', 'mm_deals()',
                             'mm_deal(bigint)', 'mm_deal_save(jsonb)', 'mm_deal_delete(bigint)',
                             'mm_deal_file(bigint, jsonb, boolean)']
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

-- Keys the pipeline keeps for itself (the deals inbox private key). No grants: only the database owner reads it.
create table if not exists core.app_secret (
    name       text primary key,
    value      text not null,
    created_at timestamptz not null default now()
);
alter table core.app_secret enable row level security;
revoke all on core.app_secret from public;
