-- REIT property lists from 10-K Schedule III (sec_reit_sched3 loader), for the REITs tab and the map's REIT dots.
create table if not exists core.reit (
    ticker          text primary key,
    cik             integer,
    name            text,
    sector          text,
    accession       text,
    filed           date,
    url             text,
    units           double precision,
    properties      integer,
    located         integer,
    reported_total  double precision,
    parsed_total    double precision,
    columns         jsonb,
    updated_at      timestamptz default now()
);
create table if not exists core.reit_property (
    ticker          text not null references core.reit (ticker) on delete cascade,
    idx             integer not null,
    name            text,
    group_label     text,
    location_text   text,
    property_type   text,
    city            text,
    state           text,
    lat             double precision,
    lon             double precision,
    precision       text,
    county_geo      text,
    encumbrances    double precision,
    initial_land    double precision,
    initial_bldg    double precision,
    gross_land      double precision,
    gross_bldg      double precision,
    gross_total     double precision,
    accum_depr      double precision,
    year_built      smallint,
    year_acquired   smallint,
    primary key (ticker, idx)
);
alter table core.reit enable row level security;
alter table core.reit_property enable row level security;

-- REITs loaded so far, for the picker
create or replace function public.mm_reits() returns jsonb
language sql stable security definer set search_path = core, public as $$
    select coalesce(jsonb_agg(jsonb_build_object('ticker', ticker, 'name', name, 'sector', sector, 'filed', filed,
                    'properties', properties, 'located', located) order by ticker), '[]'::jsonb)
    from core.reit;
$$;

-- One REIT: filing details, totals, and every Schedule III row
create or replace function public.mm_reit(p_ticker text) returns jsonb
language sql stable security definer set search_path = core, public as $$
    select jsonb_build_object(
        'ticker', r.ticker, 'cik', r.cik, 'name', r.name, 'sector', r.sector, 'accession', r.accession,
        'filed', r.filed, 'url', r.url, 'properties', r.properties, 'located', r.located,
        'reported_total', r.reported_total, 'parsed_total', r.parsed_total,
        'totals', (select jsonb_build_object('encumbrances', sum(encumbrances), 'gross_total', sum(gross_total),
                                             'accum_depr', sum(accum_depr), 'initial', sum(coalesce(initial_land, 0) + coalesce(initial_bldg, 0)))
                   from core.reit_property p where p.ticker = r.ticker),
        'by_state', (select coalesce(jsonb_agg(jsonb_build_object('state', state, 'n', n, 'gross_total', g) order by g desc nulls last), '[]'::jsonb)
                     from (select state, count(*) n, sum(gross_total) g from core.reit_property p
                           where p.ticker = r.ticker and state is not null group by state) s),
        'rows', (select coalesce(jsonb_agg(jsonb_build_object('i', idx, 'name', name, 'group', group_label,
                     'location', location_text, 'type', property_type, 'city', city, 'state', state, 'lat', lat, 'lon', lon,
                     'precision', precision, 'county', county_geo, 'encumbrances', encumbrances,
                     'initial_land', initial_land, 'initial_bldg', initial_bldg, 'gross_land', gross_land,
                     'gross_bldg', gross_bldg, 'gross_total', gross_total, 'accum_depr', accum_depr,
                     'year_built', year_built, 'year_acquired', year_acquired) order by idx), '[]'::jsonb)
                 from core.reit_property p where p.ticker = r.ticker)
    )
    from core.reit r where r.ticker = upper(p_ticker);
$$;

-- Every located property, for the map's REIT dots
create or replace function public.mm_reit_points() returns jsonb
language sql stable security definer set search_path = core, public as $$
    select coalesce(jsonb_agg(jsonb_build_array(p.ticker, p.name, round(p.lat::numeric, 4), round(p.lon::numeric, 4),
                                                p.gross_total, r.sector, p.city, p.state)), '[]'::jsonb)
    from core.reit_property p join core.reit r using (ticker)
    where p.lat is not null;
$$;

do $$
declare f text;
begin
    foreach f in array array['public.mm_reits()', 'public.mm_reit(text)', 'public.mm_reit_points()'] loop
        execute format('revoke all on function %s from public', f);
        if exists (select 1 from pg_roles where rolname = 'anon') then execute format('revoke all on function %s from anon', f); end if;
        if exists (select 1 from pg_roles where rolname = 'authenticated') then execute format('grant execute on function %s to authenticated', f); end if;
    end loop;
end $$;
