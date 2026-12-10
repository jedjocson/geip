-- Every zone in the country_timezones seed (and the home zone) must be a name this Postgres
-- knows; an unknown name would fail the mart build with a less helpful error.
select timezone
from (
    select timezone from {{ ref('country_timezones') }}
    union all
    select '{{ var("home_timezone") }}'
) z
where timezone not in (select name from pg_timezone_names)
