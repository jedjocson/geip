select country_code, indicator_code, period_date, count(*)
from {{ ref('mart_indicator_by_period') }}
group by 1, 2, 3
having count(*) > 1
