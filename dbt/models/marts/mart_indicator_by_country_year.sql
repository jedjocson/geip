-- One row per country / indicator / year: the annual indicators (World Bank) only. Monthly
-- and quarterly series are in mart_indicator_by_period.
-- yoy_* compare with the row for year - 1: NULL for the first year or after a gap.
select
    country_code,
    country_name,
    region,
    income_group,
    is_aggregate,
    indicator_code,
    indicator_name,
    unit,
    frequency,
    year,
    value,
    yoy_change,
    yoy_pct_change,
    updated_at
from {{ ref('mart_indicator_by_period') }}
where frequency = 'annual'
