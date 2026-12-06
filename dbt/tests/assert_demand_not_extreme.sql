-- WARN: demand more than 3x, or less than 1/3 of, the region's own median
-- over the last 7 days. Catches unit errors and broken meters, which show up as spikes.
{{ config(severity='warn') }}

with demand as (
    select period_utc, region_code, value_mwh
    from {{ ref('fct_region_hourly') }}
    where metric = 'D'
      and value_mwh is not null
      and period_utc >= cast(current_timestamp at time zone 'UTC' as timestamp) - interval '7' day
),

typical as (
    select region_code, approx_percentile(value_mwh, 0.5) as median_mwh
    from demand
    group by region_code
)

select
    d.period_utc,
    d.region_code,
    d.value_mwh,
    t.median_mwh,
    round(d.value_mwh / nullif(t.median_mwh, 0), 2) as ratio_to_median
from demand d
join typical t on t.region_code = d.region_code
where t.median_mwh > 0
  and (d.value_mwh > 3 * t.median_mwh or d.value_mwh < t.median_mwh / 3)
