-- Chapter 11 cases found by the bankruptcy scanner (CourtListener RECAP dockets), newest two years.
create table if not exists core.bankruptcy_case (
    docket_id     bigint primary key,
    case_name     text not null,
    court_id      text not null,
    state         text,
    date_filed    date,
    chapter       text,
    category      text not null,          -- 'Real estate owner', 'Hotel', 'Retail', ... or 'Other'
    matched       text,                   -- the words that put it in that category
    docket_number text,
    url           text,
    first_seen    timestamptz not null default now()
);
create index if not exists bankruptcy_case_filed_idx on core.bankruptcy_case (date_filed desc);
alter table core.bankruptcy_case enable row level security;

create or replace function public.mm_bankruptcies(p_days int default 180, p_all boolean default false) returns jsonb
language sql stable security definer set search_path = core, public as $$
    select jsonb_build_object(
        'cases', coalesce((
            select jsonb_agg(jsonb_build_object(
                'docket_id', c.docket_id, 'case_name', c.case_name, 'court_id', c.court_id, 'state', c.state,
                'date_filed', c.date_filed, 'chapter', c.chapter, 'category', c.category,
                'matched', c.matched, 'docket_number', c.docket_number, 'url', c.url, 'first_seen', c.first_seen)
                order by c.date_filed desc nulls last, c.case_name)
            from core.bankruptcy_case c
            where c.date_filed >= current_date - p_days and (p_all or c.category <> 'Other')), '[]'::jsonb),
        'checked_at', (select max(first_seen) from core.bankruptcy_case),
        'total_other', (select count(*) from core.bankruptcy_case where date_filed >= current_date - p_days and category = 'Other')
    );
$$;
revoke all on function public.mm_bankruptcies(int, boolean) from public;
do $$ begin
    if exists (select 1 from pg_roles where rolname = 'anon') then revoke all on function public.mm_bankruptcies(int, boolean) from anon; end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then grant execute on function public.mm_bankruptcies(int, boolean) to authenticated; end if;
end $$;
