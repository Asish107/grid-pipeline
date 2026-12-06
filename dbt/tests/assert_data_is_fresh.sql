-- ERROR if the pipeline has stopped: the newest demand hour across all regions
-- must be less than 6 hours old. Demand normally arrives within 1-2 hours.
with latest as (
    select max(period_utc) as newest_hour
    from {{ ref('fct_region_hourly') }}
    where metric = 'D'
)
select
    newest_hour,
    cast(current_timestamp at time zone 'UTC' as timestamp) as checked_at_utc
from latest
where newest_hour < cast(current_timestamp at time zone 'UTC' as timestamp) - interval '6' hour
   or newest_hour is null
