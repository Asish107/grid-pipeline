-- WARN: generation summed over fuels should match the region's total net generation.
-- Two EIA datasets describing the same thing; a gap over 5% (and 50 MWh) means one of
-- them is incomplete or wrong. Only hours older than 2 days, when both have settled.
{{ config(severity='warn') }}

with fuels as (
    select period_utc, region_code, sum(value_mwh) as fuel_total_mwh
    from {{ ref('fct_fuel_hourly') }}
    where period_utc between cast(current_timestamp at time zone 'UTC' as timestamp) - interval '7' day
                         and cast(current_timestamp at time zone 'UTC' as timestamp) - interval '2' day
    group by period_utc, region_code
),

net_gen as (
    select period_utc, region_code, value_mwh as net_generation_mwh
    from {{ ref('fct_region_hourly') }}
    where metric = 'NG'
)

select
    f.period_utc,
    f.region_code,
    f.fuel_total_mwh,
    n.net_generation_mwh,
    f.fuel_total_mwh - n.net_generation_mwh as gap_mwh
from fuels f
join net_gen n
  on n.period_utc = f.period_utc
 and n.region_code = f.region_code
where abs(f.fuel_total_mwh - n.net_generation_mwh) > greatest(50, 0.05 * abs(n.net_generation_mwh))
