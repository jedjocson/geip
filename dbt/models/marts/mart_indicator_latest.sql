-- One row per country / indicator at that series' own latest year.
-- years_behind = how many years older the row is than the newest year in the data.
with ranked as (
    select
        *,
        row_number() over (partition by country_code, indicator_code order by year desc) as rn,
        max(year) over () as max_year
    from {{ ref('mart_indicator_by_country_year') }}
)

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
    max_year - year as years_behind,
    updated_at
from ranked
where rn = 1
