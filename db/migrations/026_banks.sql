-- FDIC call report CRE screen (fdic_banks loader), for the Banks tab. Rebuilt whole on each load.
-- Per-loan-type metrics (mf = multifamily, cre = non-owner-occupied nonfarm nonresidential, cons = construction
-- and land development, all = the three together) live in seg as {type: {bal, pct_cap, nc_rate, score, tier, ...}}.
create table if not exists core.bank (
    cert            integer primary key,
    repdte          date not null,
    name            text, city text, state text, holding_co text, regulator text, website text, metro text,
    status          text,
    assets          double precision, loans double precision, lev double precision, rbc double precision,
    nc_pct_loans_all double precision, roa double precision,
    nyc             boolean,
    note            text, note_as_of text,
    seg             jsonb not null,
    updated_at      timestamptz default now()
);
create table if not exists core.bank_trend (
    repdte  date not null,
    segment text not null,
    banks   integer, bal double precision, nc double precision, pd30 double precision,
    bal_ex  double precision, nc_ex double precision,
    primary key (repdte, segment)
);
create table if not exists core.bank_meta (id smallint primary key, meta jsonb, updated_at timestamptz default now());
alter table core.bank enable row level security;
alter table core.bank_trend enable row level security;
alter table core.bank_meta enable row level security;

-- Everything the Banks tab shows: banks with any CRE book, the industry trend by loan type, and what the trend excludes.
create or replace function public.mm_banks() returns jsonb
language sql stable security definer set search_path = core, public as $$
    select jsonb_build_object(
        'meta', (select meta || jsonb_build_object('updated_at', updated_at) from core.bank_meta where id = 1),
        'trend', (select coalesce(jsonb_agg(to_jsonb(t) order by segment, repdte), '[]'::jsonb) from core.bank_trend t),
        'banks', (select coalesce(jsonb_agg(jsonb_build_object(
                    'cert', cert, 'name', name, 'city', city, 'state', state, 'metro', metro, 'holding_co', holding_co,
                    'website', website, 'status', status, 'assets', assets, 'lev', round(lev::numeric, 4), 'nyc', nyc,
                    'note', note, 'note_as_of', note_as_of,
                    -- per loan type, a fixed-order array (see BANK_SEG_FIELDS in web/src/types.ts), or null with no balance
                    'seg', (select jsonb_object_agg(k, case when (s->>'bal')::float > 0 then jsonb_build_array((s->'bal'), to_jsonb(round((s->>'pct_loans')::numeric, 4)), to_jsonb(round((s->>'pct_cap')::numeric, 4)), (s->'pd30'), (s->'nc'), to_jsonb(round((s->>'pd_rate')::numeric, 4)), to_jsonb(round((s->>'nc_rate')::numeric, 4)), to_jsonb(round((s->>'nc_rate_yr')::numeric, 4)), to_jsonb(round((s->>'nc_chg_q')::numeric, 4)), to_jsonb(round((s->>'nc_chg_yoy')::numeric, 4)), to_jsonb(round((s->>'nco_rate')::numeric, 4)), to_jsonb(round((s->>'bal_chg_yoy')::numeric, 4)), (s->'score'), (s->'tier')) end)
                            from jsonb_each(seg) as x(k, s)))
                  order by (seg -> 'all' ->> 'bal')::float desc nulls last), '[]'::jsonb)
                  from core.bank where (seg -> 'all' ->> 'bal')::float > 0)
    );
$$;

do $$
begin
    revoke all on function public.mm_banks() from public;
    if exists (select 1 from pg_roles where rolname = 'anon') then revoke all on function public.mm_banks() from anon; end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then grant execute on function public.mm_banks() to authenticated; end if;
end $$;
