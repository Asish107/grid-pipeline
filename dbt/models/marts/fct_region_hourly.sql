-- One row per (hour, region, metric): the newest copy wins.
--
-- Incremental Iceberg table: each dbt run only reads the last 4 days of raw
-- files and MERGEs them in, so the cost stays flat as raw grows forever.
{{
  config(
    materialized='incremental',
    table_type='iceberg',
    incremental_strategy='merge',
    unique_key=['period_utc', 'region_code', 'metric'],
    partitioned_by=['day(period_utc)'],
    on_schema_change='append_new_columns'
  )
}}

with source_rows as (

    select *
    from {{ ref('stg_eia_region_hourly') }}
    {% if is_incremental() %}
    -- 72h lookback + 1 day of slack
    where run_date >= date_format(current_date - interval '4' day, '%Y-%m-%d')
    {% endif %}

),

ranked as (

    select
        *,
        row_number() over (
            partition by period_utc, region_code, metric
            order by ingested_at desc
        ) as rn
    from source_rows

)

-- Athena Iceberg tables need timestamp(6), so cast both time columns.
select
    cast(period_utc as timestamp(6))  as period_utc,
    region_code,
    region_name,
    metric,
    metric_name,
    value_mwh,
    cast(ingested_at as timestamp(6)) as ingested_at
from ranked
where rn = 1
