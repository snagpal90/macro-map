-- CMBS loan list for the Distress tab: each property row gets its county (and state) so the list can be filtered
-- by metro, county or state. The sec_cmbs loader fills these after every run.
alter table core.cmbs_loan add column if not exists geo_id text;       -- county geo id, matched from state + county name
alter table core.cmbs_loan add column if not exists state_fips text;
create index if not exists cmbs_loan_geo_idx on core.cmbs_loan (geo_id);
create index if not exists cmbs_loan_state_fips_idx on core.cmbs_loan (state_fips);

-- Filtered list of CMBS property rows, largest balance first, plus totals for the filter.
--   p_geo_id      nation:US / state:36 / cbsa:35620 / county:36061, or null for everywhere
--   p_ptype       property type code (MF, OF, RT, IN, LO, MU, HC, SS, WH, MH, ...) or null
--   p_months      maturity on or before today + this many months (already-matured loans included), or null
--   p_max_dscr    DSCR (NOI basis) below this, loans reporting one, or null
--   p_status      'dq' (30+ days or non-performing matured), 'late' (any lateness or matured balloon), or null
create or replace function public.mm_cmbs_loans(p_geo_id text default null, p_ptype text default null,
        p_months int default null, p_max_dscr real default null, p_status text default null, p_limit int default 500)
returns jsonb
language sql stable security definer set search_path = core, public as $$
    with deal as (
        select distinct on (trust_cik) trust_cik, company from core.cmbs_filing order by trust_cik, filed desc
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
            'dq', coalesce(sum(balance) filter (where status in ('1', '2', '3', '5', '6')), 0)) from f),
        'by_type', coalesce((select jsonb_agg(jsonb_build_object('ptype', ptype, 'properties', n, 'balance', b) order by b desc)
                             from (select coalesce(ptype, 'ZZ') ptype, count(*) n, sum(balance) b from base group by 1) t), '[]'::jsonb),
        'rows', coalesce((select jsonb_agg(r order by (r->>'balance')::numeric desc) from (
            select jsonb_build_object(
                'property_name', f.property_name, 'city', f.city, 'state', f.state, 'geo_id', f.geo_id,
                'ptype', f.ptype, 'balance', f.balance, 'maturity', f.maturity, 'status', f.status,
                'dscr', f.dscr, 'occupancy', f.occupancy, 'modified', f.modified, 'report_end', f.report_end,
                'trust_cik', f.trust_cik, 'asset_number', f.asset_number, 'deal', d.company) r
            from f left join deal d using (trust_cik)
            order by f.balance desc nulls last limit greatest(0, least(p_limit, 2000))) x), '[]'::jsonb)
    );
$$;
revoke all on function public.mm_cmbs_loans(text, text, int, real, text, int) from public;
do $$ begin
    if exists (select 1 from pg_roles where rolname = 'anon') then revoke all on function public.mm_cmbs_loans(text, text, int, real, text, int) from anon; end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then grant execute on function public.mm_cmbs_loans(text, text, int, real, text, int) to authenticated; end if;
end $$;
