select country_code, count(*)
from {{ ref('mart_country_timezone_overlap') }}
group by 1
having count(*) > 1
