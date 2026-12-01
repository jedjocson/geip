-- Year-over-year change for every observation that has a previous reporting period.
select
    *,
    lag(value) over w as previous_value,
    year - lag(year) over w as years_since_previous,
    value - lag(value) over w as change,
    case when lag(value) over w <> 0
         then (value - lag(value) over w) / abs(lag(value) over w) * 100
    end as pct_change
from {{ ref('fct_observation') }}
window w as (partition by country_code, indicator_code order by year)
