-- Staging: rename, cast, and group EIA's ~16 fuel codes into 7 groups people recognise.
select
    date_parse(period, '%Y-%m-%dT%H')                        as period_utc,
    respondent                                               as region_code,
    respondent_name                                          as region_name,
    fueltype                                                 as fuel_code,
    type_name                                                as fuel_name,
    case
        when fueltype = 'NG'                 then 'Natural gas'
        when fueltype = 'COL'                then 'Coal'
        when fueltype = 'NUC'                then 'Nuclear'
        when fueltype = 'WAT'                then 'Hydro'
        when fueltype in ('WND', 'WNB')      then 'Wind'
        when fueltype in ('SUN', 'SNB')      then 'Solar'
        else 'Other'  -- oil, geothermal, batteries, pumped storage, unknown
    end                                                      as fuel_group,
    -- Storage is negative while charging, so values can be below zero.
    try_cast(value as double)                                as value_mwh,
    cast(from_iso8601_timestamp(ingested_at) as timestamp)   as ingested_at,
    run_date
from {{ source('grid_raw', 'eia_fuel_type_hourly') }}
