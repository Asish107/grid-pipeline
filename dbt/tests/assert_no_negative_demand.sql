-- ERROR: demand and demand forecast can never be negative.
-- (Net generation and interchange CAN be negative: a region that imports
--  power has negative interchange, so those metrics are not checked here.)
select
    period_utc,
    region_code,
    metric,
    value_mwh
from {{ ref('fct_region_hourly') }}
where metric in ('D', 'DF')
  and value_mwh < 0
