-- Most recent reported value for each country and indicator.
select distinct on (country_code, indicator_code) *
from {{ ref('fct_observation_change') }}
order by country_code, indicator_code, year desc
