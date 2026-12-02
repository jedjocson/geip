-- One row per country / indicator at that series' own latest period, any frequency.
-- years_behind = how many years older the row is than the newest year among indicators of
-- the same frequency (so annual data isn't counted as behind just because monthly data
-- already reaches into the next year).
with ranked as (
    select
        *,
        row_number() over (partition by country_code, indicator_code order by period_date desc) as rn,
        max(year) over (partition by frequency) as max_year
    from {{ ref('mart_indicator_by_period') }}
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
    updated_at,
    period_date,
    period_label,
    source
from ranked
where rn = 1
