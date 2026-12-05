-- The first grid load (2026-12-05) used an incomplete substation list (422 big substations nationally).
-- Remove those values; the rebuilt layers come from the national lines file, dated December 2021.
delete from core.observation o
using core.metric m
where o.metric_key = m.metric_key
  and m.metric_id in ('grid_hv_sub_km', 'grid_ehv_sub_km', 'grid_hv_subs')
  and o.period = date '2021-01-01';
