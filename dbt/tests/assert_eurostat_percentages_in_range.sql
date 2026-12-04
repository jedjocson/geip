-- Eurostat percentage indicators (unit PC_*) must be between 0 and 100.
select country_code, indicator_code, year, value
from {{ ref('observation') }}
where indicator_code like 'ESTAT.%.PC\_%'
    and (value < 0 or value > 100)
