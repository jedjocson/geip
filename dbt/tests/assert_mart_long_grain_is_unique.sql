select country_code, indicator_code, year, count(*)
from {{ ref('mart_indicator_by_country_year') }}
group by 1, 2, 3
having count(*) > 1
