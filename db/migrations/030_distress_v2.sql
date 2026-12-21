-- Distress v2: forward-looking bank warnings, CMBS debt yield and outreach fields, CMBS placement by ZIP.

-- ---- Banks: bank-level early warnings (fdic_banks loader fills them; null until its next run) ----
alter table core.bank add column if not exists cre_growth_3y double precision;    -- all CRE balance vs 12 quarters ago
alter table core.bank add column if not exists unreal_loss double precision;      -- AFS + HTM securities, amortized cost minus fair value ($)
alter table core.bank add column if not exists unreal_pct_t1 double precision;    -- unreal_loss / Tier 1 capital
alter table core.bank add column if not exists wholesale_pct double precision;    -- (FHLB advances + brokered deposits) / liabilities
alter table core.bank add column if not exists warn jsonb;                        -- warning keys, see WARN in fdic_banks.py

create or replace function public.mm_banks() returns jsonb
language sql stable security definer set search_path = core, public as $$
    select jsonb_build_object(
        'meta', (select meta || jsonb_build_object('updated_at', updated_at) from core.bank_meta where id = 1),
        'trend', (select coalesce(jsonb_agg(to_jsonb(t) order by segment, repdte), '[]'::jsonb) from core.bank_trend t),
        'banks', (select coalesce(jsonb_agg(jsonb_build_object(
                    'cert', cert, 'name', name, 'city', city, 'state', state, 'metro', metro, 'holding_co', holding_co,
                    'website', website, 'status', status, 'assets', assets, 'lev', round(lev::numeric, 4), 'nyc', nyc,
                    'note', note, 'note_as_of', note_as_of,
                    'cre_growth_3y', round(cre_growth_3y::numeric, 4), 'unreal_loss', unreal_loss,
                    'unreal_pct_t1', round(unreal_pct_t1::numeric, 4), 'wholesale_pct', round(wholesale_pct::numeric, 4),
                    'warn', coalesce(warn, '[]'::jsonb),
                    -- per loan type, a fixed-order array (see BANK_SEG_FIELDS in web/src/types.ts), or null with no balance
                    'seg', (select jsonb_object_agg(k, case when (s->>'bal')::float > 0 then jsonb_build_array((s->'bal'), to_jsonb(round((s->>'pct_loans')::numeric, 4)), to_jsonb(round((s->>'pct_cap')::numeric, 4)), (s->'pd30'), (s->'nc'), to_jsonb(round((s->>'pd_rate')::numeric, 4)), to_jsonb(round((s->>'nc_rate')::numeric, 4)), to_jsonb(round((s->>'nc_rate_yr')::numeric, 4)), to_jsonb(round((s->>'nc_chg_q')::numeric, 4)), to_jsonb(round((s->>'nc_chg_yoy')::numeric, 4)), to_jsonb(round((s->>'nco_rate')::numeric, 4)), to_jsonb(round((s->>'bal_chg_yoy')::numeric, 4)), (s->'score'), (s->'tier'), to_jsonb(round((s->>'pd_chg_q')::numeric, 4))) end)
                            from jsonb_each(seg) as x(k, s)))
                  order by (seg -> 'all' ->> 'bal')::float desc nulls last), '[]'::jsonb)
                  from core.bank where (seg -> 'all' ->> 'bal')::float > 0)
    );
$$;

-- ---- CMBS: fields for debt yield and the outreach list (filled as each trust's next monthly report is read) ----
alter table core.cmbs_loan add column if not exists address    text;
alter table core.cmbs_loan add column if not exists units      real;
alter table core.cmbs_loan add column if not exists sqft       real;
alter table core.cmbs_loan add column if not exists noi        numeric;   -- property's most recent NOI, annualized
alter table core.cmbs_loan add column if not exists value      numeric;   -- most recent valuation (else at securitization)
alter table core.cmbs_loan add column if not exists debt_yield real;      -- loan-level: sum of property NOI / loan balance
alter table core.cmbs_loan add column if not exists originator text;
alter table core.cmbs_loan add column if not exists servicer   text;      -- primary servicer
alter table core.cmbs_loan add column if not exists ss_since   date;      -- in special servicing since (no return after it)
alter table core.cmbs_loan add column if not exists workout    text;      -- CREFC workout strategy code

-- ZIP -> county (largest land-area share of the ZCTA), for placing CMBS properties.
create table if not exists core.zip_county (zip text primary key, geo_id text not null);
alter table core.zip_county enable row level security;

drop function if exists public.mm_cmbs_loans(text, text, int, real, text, int);
--   p_max_dy   debt yield below this (fraction, e.g. 0.08), loans reporting NOI, or null
--   p_special  true: only loans in special servicing
create or replace function public.mm_cmbs_loans(p_geo_id text default null, p_ptype text default null,
        p_months int default null, p_max_dscr real default null, p_status text default null, p_limit int default 500,
        p_max_dy real default null, p_special boolean default null)
returns jsonb
language sql stable security definer set search_path = core, public as $$
    with deal as (
        select distinct on (trust_cik) trust_cik, company, accession from core.cmbs_filing order by trust_cik, filed desc
    ),
    counties as (
        select from_geo as geo_id from core.geo_crosswalk
        where p_geo_id like 'cbsa:%' and to_geo = p_geo_id and method = 'membership' and from_geo like 'county:%'
    ),
    base as (
        select l.* from core.cmbs_loan l
        where (p_geo_id is null or p_geo_id = 'nation:US'
               or (p_geo_id like 'county:%' and l.geo_id = p_geo_id)
               or (p_geo_id like 'state:%' and l.state_fips = split_part(p_geo_id, ':', 2))
               or (p_geo_id like 'cbsa:%' and l.geo_id in (select geo_id from counties)))
          and (p_months is null or l.maturity <= current_date + make_interval(months => p_months))
          and (p_max_dscr is null or l.dscr < p_max_dscr)
          and (p_max_dy is null or l.debt_yield < p_max_dy)
          and (p_special is not true or l.ss_since is not null)
          and (p_status is null
               or (p_status = 'dq' and l.status in ('1', '2', '3', '5', '6'))
               or (p_status = 'late' and l.status in ('1', '2', '3', '4', '5', '6', 'A', 'B')))
    ),
    f as (select * from base where p_ptype is null or ptype = p_ptype)
    select jsonb_build_object(
        'as_of', (select max(report_end) from f),
        'summary', (select jsonb_build_object(
            'properties', count(*),
            'loans', count(distinct (trust_cik, asset_number)),
            'balance', coalesce(sum(balance), 0),
            'maturing_12m', coalesce(sum(balance) filter (where maturity <= current_date + interval '12 months'), 0),
            'dq', coalesce(sum(balance) filter (where status in ('1', '2', '3', '5', '6')), 0),
            'dscr_reported', coalesce(sum(balance) filter (where dscr is not null), 0),
            'dscr_below_115', coalesce(sum(balance) filter (where dscr < 1.15), 0),
            'dy_reported', coalesce(sum(balance) filter (where debt_yield is not null), 0),
            'debt_yield', sum(balance * debt_yield) filter (where debt_yield is not null) / nullif(sum(balance) filter (where debt_yield is not null), 0),
            'refi_gap', coalesce(sum(balance) filter (where maturity <= current_date + interval '12 months' and debt_yield < 0.08), 0),
            'special', coalesce(sum(balance) filter (where ss_since is not null), 0)) from f),
        'by_type', coalesce((select jsonb_agg(jsonb_build_object('ptype', ptype, 'properties', n, 'balance', b) order by b desc)
                             from (select coalesce(ptype, 'ZZ') ptype, count(*) n, sum(balance) b from base group by 1) t), '[]'::jsonb),
        'rows', coalesce((select jsonb_agg(r order by (r->>'balance')::numeric desc) from (
            select jsonb_build_object(
                'property_name', f.property_name, 'address', f.address, 'city', f.city, 'state', f.state, 'zip', f.zip,
                'geo_id', f.geo_id, 'ptype', f.ptype, 'units', f.units, 'sqft', f.sqft,
                'balance', f.balance, 'maturity', f.maturity, 'status', f.status,
                'dscr', f.dscr, 'debt_yield', f.debt_yield, 'noi', f.noi, 'value', f.value,
                'occupancy', f.occupancy, 'modified', f.modified, 'report_end', f.report_end,
                'originator', f.originator, 'servicer', f.servicer, 'ss_since', f.ss_since, 'workout', f.workout,
                'trust_cik', f.trust_cik, 'asset_number', f.asset_number, 'deal', d.company, 'accession', d.accession) r
            from f left join deal d using (trust_cik)
            order by f.balance desc nulls last limit greatest(0, least(p_limit, 5000))) x), '[]'::jsonb)
    );
$$;

revoke all on function public.mm_cmbs_loans(text, text, int, real, text, int, real, boolean) from public;
do $$ begin
    if exists (select 1 from pg_roles where rolname = 'anon') then
        revoke all on function public.mm_cmbs_loans(text, text, int, real, text, int, real, boolean) from anon;
        revoke all on function public.mm_banks() from anon;
    end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then
        grant execute on function public.mm_cmbs_loans(text, text, int, real, text, int, real, boolean) to authenticated;
        grant execute on function public.mm_banks() to authenticated;
    end if;
end $$;
