-- ERROR if the fuel dedupe breaks: each (hour, region, fuel code) must appear once.
select period_utc, region_code, fuel_code, count(*) as copies
from {{ ref('fct_fuel_hourly') }}
group by period_utc, region_code, fuel_code
having count(*) > 1
