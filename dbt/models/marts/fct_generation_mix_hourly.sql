-- Dashboard shape: one row per (hour, region, fuel group), summed over fuel codes.
{{ config(materialized='view') }}

select
    period_utc,
    region_code,
    max(region_name)  as region_name,
    fuel_group,
    sum(value_mwh)    as value_mwh
from {{ ref('fct_fuel_hourly') }}
group by period_utc, region_code, fuel_group
