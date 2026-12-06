-- Wide, dashboard-friendly shape: one row per (hour, region),
-- one column per metric. A view, so it is always in sync with fct_region_hourly.
{{ config(materialized='view') }}

select
    period_utc,
    region_code,
    max(region_name)                                        as region_name,
    max(case when metric = 'D'  then value_mwh end)         as demand_mwh,
    max(case when metric = 'DF' then value_mwh end)         as demand_forecast_mwh,
    max(case when metric = 'NG' then value_mwh end)         as net_generation_mwh,
    max(case when metric = 'TI' then value_mwh end)         as total_interchange_mwh
from {{ ref('fct_region_hourly') }}
group by period_utc, region_code
