-- Staging: rename, cast types. No business logic, no filtering.
select
    date_parse(period, '%Y-%m-%dT%H')          as period_utc,
    respondent                                 as region_code,
    respondent_name                            as region_name,
    type                                       as metric,
    type_name                                  as metric_name,
    try_cast(value as double)                  as value_mwh,
    -- Athena views can't hold "timestamp with time zone"; the value is UTC,
    -- so drop the zone and keep a plain timestamp.
    cast(from_iso8601_timestamp(ingested_at) as timestamp) as ingested_at,
    run_date
from {{ source('grid_raw', 'eia_region_hourly') }}
