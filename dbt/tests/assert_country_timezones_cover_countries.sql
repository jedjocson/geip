-- Every country needs a time zone in the country_timezones seed, or it silently drops out of
-- mart_country_timezone_overlap.
select c.country_code, c.country_name
from {{ ref('country') }} c
left join {{ ref('country_timezones') }} tz using (country_code)
where tz.country_code is null
