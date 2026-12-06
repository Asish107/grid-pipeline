-- One row per (hour, region, fuel code): the newest copy wins.
-- Same incremental Iceberg + MERGE pattern as fct_region_hourly.
{{
  config(
    materialized='incremental',
    table_type='iceberg',
    incremental_strategy='merge',
    unique_key=['period_utc', 'region_code', 'fuel_code'],
    partitioned_by=['day(period_utc)'],
    on_schema_change='append_new_columns'
  )
}}

with source_rows as (

    select *
    from {{ ref('stg_eia_fuel_type_hourly') }}
    {% if is_incremental() %}
    where run_date >= date_format(current_date - interval '4' day, '%Y-%m-%d')
    {% endif %}

),

ranked as (

    select
        *,
        row_number() over (
            partition by period_utc, region_code, fuel_code
            order by ingested_at desc
        ) as rn
    from source_rows

)

select
    cast(period_utc as timestamp(6))  as period_utc,
    region_code,
    region_name,
    fuel_code,
    fuel_name,
    fuel_group,
    value_mwh,
    cast(ingested_at as timestamp(6)) as ingested_at
from ranked
where rn = 1
