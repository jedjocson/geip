select country_code, indicator_code, count(*)
from {{ ref('mart_indicator_latest') }}
group by 1, 2
having count(*) > 1
