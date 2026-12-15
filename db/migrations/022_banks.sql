-- FDIC call report multifamily screen (fdic_banks loader), for the Banks tab. Rebuilt whole on each load.
create table if not exists core.bank (
    cert            integer primary key,
    repdte          date not null,
    name            text, city text, state text, holding_co text, regulator text, website text, metro text,
    status          text,
    assets          double precision, loans double precision, mf double precision,
    mf_pct_loans    double precision, mf_pct_cap double precision, cre_pct_cap double precision,
    lev             double precision, rbc double precision,
    pd30            double precision, pd90 double precision, nonaccrual double precision, nc double precision,
    pd_rate         double precision, nc_rate double precision,
    nc_rate_prev    double precision, nc_rate_yr double precision, nc_rate_2y double precision,
    nc_chg_q        double precision, nc_chg_yoy double precision,
    nco_ytd         double precision, nco_rate double precision, mf_chg_yoy double precision,
    nc_pct_loans_all double precision, roa double precision,
    nyc             boolean,
    problem         double precision, pts_sev double precision, pts_conc double precision, pts_trend double precision, pts_cap double precision,
    score           double precision,
    tier            smallint,
    note            text, note_as_of text,
    updated_at      timestamptz default now()
);
create table if not exists core.bank_mf_trend (
    repdte  date primary key,
    banks   integer, mf double precision, nc double precision, pd30 double precision,
    mf_ex   double precision, nc_ex double precision
);
create table if not exists core.bank_meta (id smallint primary key, meta jsonb, updated_at timestamptz default now());
alter table core.bank enable row level security;
alter table core.bank_mf_trend enable row level security;
alter table core.bank_meta enable row level security;

-- Everything the Banks tab shows: banks with a multifamily book, the industry trend, and what the score excludes.
create or replace function public.mm_banks() returns jsonb
language sql stable security definer set search_path = core, public as $$
    select jsonb_build_object(
        'meta', (select meta || jsonb_build_object('updated_at', updated_at) from core.bank_meta where id = 1),
        'trend', (select coalesce(jsonb_agg(to_jsonb(t) order by repdte), '[]'::jsonb) from core.bank_mf_trend t),
        'banks', (select coalesce(jsonb_agg(jsonb_build_object(
                    'cert', cert, 'name', name, 'city', city, 'state', state, 'metro', metro, 'holding_co', holding_co,
                    'website', website, 'status', status, 'assets', assets, 'mf', mf, 'mf_pct_loans', round(mf_pct_loans::numeric, 4),
                    'mf_pct_cap', round(mf_pct_cap::numeric, 3), 'cre_pct_cap', round(cre_pct_cap::numeric, 3), 'lev', round(lev::numeric, 4),
                    'pd30', pd30, 'nc', nc, 'pd_rate', round(pd_rate::numeric, 4), 'nc_rate', round(nc_rate::numeric, 4),
                    'nc_rate_yr', round(nc_rate_yr::numeric, 4), 'nc_chg_q', round(nc_chg_q::numeric, 4), 'nc_chg_yoy', round(nc_chg_yoy::numeric, 4),
                    'nco_rate', round(nco_rate::numeric, 4), 'mf_chg_yoy', round(mf_chg_yoy::numeric, 3), 'nyc', nyc,
                    'score', score, 'tier', tier, 'note', note, 'note_as_of', note_as_of)
                  order by score desc nulls last, mf desc), '[]'::jsonb)
                  from core.bank where mf > 0)
    );
$$;

do $$
begin
    revoke all on function public.mm_banks() from public;
    if exists (select 1 from pg_roles where rolname = 'anon') then revoke all on function public.mm_banks() from anon; end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then grant execute on function public.mm_banks() to authenticated; end if;
end $$;
