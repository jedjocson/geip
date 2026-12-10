-- Overlap can't be negative or longer than the workday itself.
select country_code, ph_overlap_winter_h, ph_overlap_summer_h
from {{ ref('mart_country_timezone_overlap') }}
where ph_overlap_winter_h not between 0 and {{ var('workday_end_hour') - var('workday_start_hour') }}
   or ph_overlap_summer_h not between 0 and {{ var('workday_end_hour') - var('workday_start_hour') }}
