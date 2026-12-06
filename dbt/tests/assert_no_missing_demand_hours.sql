-- WARN: hours missing in the middle of a region's demand series (last 7 days).
-- EIA really does have gaps, so this warns instead of failing the build.
{{ config(severity='warn') }}

with demand as (
    select period_utc, region_code
    from {{ ref('fct_region_hourly') }}
    where metric = 'D'
      and period_utc >= cast(current_timestamp at time zone 'UTC' as timestamp) - interval '7' day
),

bounds as (
    select region_code, min(period_utc) as first_hour, max(period_utc) as last_hour
    from demand
    group by region_code
),

expected as (
    -- every hour between the region's first and last reported hour
    select b.region_code, h.expected_hour
    from bounds b
    cross join unnest(sequence(b.first_hour, b.last_hour, interval '1' hour)) as h(expected_hour)
)

select e.region_code, e.expected_hour as missing_hour
from expected e
left join demand d
  on d.region_code = e.region_code
 and d.period_utc = e.expected_hour
where d.period_utc is null
