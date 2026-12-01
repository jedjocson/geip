-- Years must be plausible: 1900 to next year (a source never reports further ahead).
select *
from {{ ref('stg_observation') }}
where year < 1900 or year > extract(year from current_date) + 1
