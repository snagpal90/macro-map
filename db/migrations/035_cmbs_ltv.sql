-- LTV of the whole loan. Big loans are split across deals: a deal's balance is its own note, but the value is the whole
-- property's, so balance / value understated LTV. The loader now stores LTV with the balance grossed up to the whole loan.
alter table core.cmbs_loan add column if not exists ltv real;         -- loan-level: whole loan balance / value of all its properties
alter table core.cmbs_loan add column if not exists split boolean;    -- one deal's slice of a bigger loan; null = the report can't tell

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
                'dscr', f.dscr, 'debt_yield', f.debt_yield, 'ltv', f.ltv, 'split', f.split, 'noi', f.noi, 'value', f.value,
                'occupancy', f.occupancy, 'modified', f.modified, 'report_end', f.report_end,
                'originator', f.originator, 'servicer', f.servicer, 'ss_since', f.ss_since, 'workout', f.workout,
                'trust_cik', f.trust_cik, 'asset_number', f.asset_number, 'deal', d.company, 'accession', d.accession) r
            from f left join deal d using (trust_cik)
            order by f.balance desc nulls last limit greatest(0, least(p_limit, 5000))) x), '[]'::jsonb)
    );
$$;
