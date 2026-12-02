-- One current value per country / indicator / period.
select country_code, indicator_code, period_date, count(*) as n
from {{ ref('observation') }}
group by 1, 2, 3
having count(*) > 1
