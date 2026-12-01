select country_code, year, count(*)
from {{ ref('mart_country_year_wide') }}
group by 1, 2
having count(*) > 1
