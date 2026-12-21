-- Research studies shown in the app (Projections tab). Each study writes one JSON file in studies/<name>/,
-- which `python -m pipeline sync-studies` copies here when it changes. Readable only by signed-in users.
create table if not exists core.study (
    name        text primary key,
    body        jsonb not null,
    sha256      text not null,
    updated_at  timestamptz not null default now()
);
alter table core.study enable row level security;

create or replace function public.mm_study(p_name text) returns jsonb
language sql stable security definer set search_path = core, public as $$
    select body || jsonb_build_object('synced_at', updated_at) from core.study where name = p_name;
$$;

do $$
begin
    revoke all on function public.mm_study(text) from public;
    if exists (select 1 from pg_roles where rolname = 'anon') then revoke all on function public.mm_study(text) from anon; end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then grant execute on function public.mm_study(text) to authenticated; end if;
end $$;
