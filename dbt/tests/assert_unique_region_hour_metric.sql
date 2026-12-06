-- ERROR if the dedupe ever breaks: each (hour, region, metric) must appear once.
-- Returns the offending keys; dbt fails the test if any row comes back.
select
    period_utc,
    region_code,
    metric,
    count(*) as copies
from {{ ref('fct_region_hourly') }}
group by period_utc, region_code, metric
having count(*) > 1
