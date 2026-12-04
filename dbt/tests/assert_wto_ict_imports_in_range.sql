-- ICT services imports: between 0 and US$1 trillion (the largest is about US$140bn).
select country_code, indicator_code, year, value
from {{ ref('observation') }}
where indicator_code = 'WTO.BAT_BV_M.SI'
    and (value < 0 or value > 1e12)
