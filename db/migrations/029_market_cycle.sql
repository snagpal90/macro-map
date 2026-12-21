-- Market cycle view (pipeline/market_cycle.py): multifamily rent momentum, supply and yield by metro, 100k+ residents.
create table if not exists core.market_cycle (
    geo_id           text primary key,
    pop              double precision,
    mf_rent_3m       double precision,   -- % a year, annualised from 3 months
    mf_rent_6m       double precision,   -- % a year, annualised from 6 months
    mf_rent_12m      double precision,   -- %
    rent_vs_peak     double precision,   -- % vs the highest month in the last 5 years
    pipeline_pct     double precision,   -- 5+ unit permits, last 2 years, % of housing units
    permits_vs_peak  double precision,   -- latest year vs 2021-23 peak, %
    permits_latest   double precision,
    gross_yield      double precision,   -- %
    jobs_12m         double precision,   -- %
    pop_1y           double precision    -- %
);
create table if not exists core.market_cycle_meta (id integer primary key, asof jsonb, updated_at timestamptz);
alter table core.market_cycle enable row level security;
alter table core.market_cycle_meta enable row level security;

create or replace function public.mm_market_cycle() returns jsonb
language sql stable security definer set search_path = core, public as $$
    select jsonb_build_object(
        'asof', (select asof from core.market_cycle_meta where id = 1),
        'updated_at', (select updated_at from core.market_cycle_meta where id = 1),
        'rows', (select coalesce(jsonb_agg(to_jsonb(c) || jsonb_build_object('name', g.name, 'code', split_part(c.geo_id, ':', 2))
                                           order by c.pop desc), '[]'::jsonb)
                 from core.market_cycle c join core.geography g using (geo_id)));
$$;

do $$
begin
    revoke all on function public.mm_market_cycle() from public;
    if exists (select 1 from pg_roles where rolname = 'anon') then revoke all on function public.mm_market_cycle() from anon; end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then grant execute on function public.mm_market_cycle() to authenticated; end if;
end $$;
