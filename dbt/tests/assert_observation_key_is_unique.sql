-- One current value per country / indicator / year.
select country_code, indicator_code, year, count(*) as n
from {{ ref('stg_observation') }}
group by 1, 2, 3
having count(*) > 1
