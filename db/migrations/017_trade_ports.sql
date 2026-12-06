-- Imports by port of entry (Census porths): each port's trailing-12-month totals and its mix by country and product.
create table if not exists core.trade_port (
    port              text primary key,
    port_name         text,
    cbsa_geo          text,
    state_fips        text,
    period            date,
    imports_12m_usd   double precision,
    container_12m_usd double precision,
    air_12m_usd       double precision,
    vessel_tons_12m   double precision
);
create table if not exists core.trade_port_mix (
    port      text not null,
    kind      text not null check (kind in ('country', 'product')),
    code      text not null,
    name      text,
    value_usd double precision not null,
    primary key (port, kind, code)
);
alter table core.trade_port enable row level security;
alter table core.trade_port_mix enable row level security;

-- For a metro, state or the nation: its ports, and where their imports come from (top countries and products)
create or replace function public.mm_trade(p_geo_id text) returns jsonb
language sql stable security definer set search_path = core, public as $$
    with p as (
        select * from core.trade_port t
        where case split_part(p_geo_id, ':', 1)
                  when 'cbsa' then t.cbsa_geo = p_geo_id
                  when 'state' then t.state_fips = split_part(p_geo_id, ':', 2)
                  when 'nation' then true
                  else false end
    ),
    m as (
        select x.kind, x.code, max(x.name) as name, sum(x.value_usd) as value
        from core.trade_port_mix x join p using (port) group by x.kind, x.code
    )
    select jsonb_build_object(
        'geo_id', p_geo_id,
        'period', (select max(period) from p),
        'total', (select coalesce(sum(imports_12m_usd), 0) from p),
        'ports', (select coalesce(jsonb_agg(jsonb_build_object('name', port_name, 'value', imports_12m_usd,
                                                               'container', container_12m_usd, 'air', air_12m_usd)
                                            order by imports_12m_usd desc nulls last), '[]'::jsonb)
                  from (select * from p where coalesce(imports_12m_usd, 0) > 0 order by imports_12m_usd desc limit 8) q),
        'countries', (select coalesce(jsonb_agg(jsonb_build_object('code', code, 'name', name, 'value', value)
                                                order by value desc), '[]'::jsonb)
                      from (select * from m where kind = 'country' order by value desc limit 8) q),
        'products', (select coalesce(jsonb_agg(jsonb_build_object('code', code, 'name', name, 'value', value)
                                               order by value desc), '[]'::jsonb)
                     from (select * from m where kind = 'product' order by value desc limit 8) q)
    );
$$;
revoke all on function public.mm_trade(text) from public;
do $$ begin
    if exists (select 1 from pg_roles where rolname = 'anon') then revoke all on function public.mm_trade(text) from anon; end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then grant execute on function public.mm_trade(text) to authenticated; end if;
end $$;
