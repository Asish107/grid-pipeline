-- One row per EIA respondent, labelled as a real grid operator or a roll-up.
-- Roll-ups (US48, TEX, ...) add up balancing authorities, so mixing the two
-- in one ranking or sum counts the same power twice.
{{ config(materialized='view') }}

with regions as (
    select region_code, max(region_name) as region_name
    from {{ ref('fct_region_hourly') }}
    group by region_code
)

select
    r.region_code,
    r.region_name,
    case when ru.region_code is not null then 'rollup' else 'balancing_authority' end as region_type
from regions r
left join {{ ref('eia_rollup_regions') }} ru
  on ru.region_code = r.region_code
