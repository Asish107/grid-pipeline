-- Dashboard shape: one row per (hour, region, fuel group), summed over fuel codes.
{{ config(materialized='view') }}

with mix as (
    select
        period_utc,
        region_code,
        max(region_name)  as region_name,
        fuel_group,
        sum(value_mwh)    as value_mwh
    from {{ ref('fct_fuel_hourly') }}
    group by period_utc, region_code, fuel_group
)

select
    m.*,
    case when ru.region_code is not null then 'rollup' else 'balancing_authority' end as region_type
from mix m
left join {{ ref('eia_rollup_regions') }} ru
  on ru.region_code = m.region_code
