-- One row per country: its time zone, UTC offsets and how many hours its workday overlaps a
-- workday in the home zone (var home_timezone, Asia/Manila), in winter and in summer. Both
-- workdays run workday_start_hour to workday_end_hour local time. Postgres applies each zone's
-- daylight-saving rules on the reference dates, so the Philippines (no DST) gains an hour with
-- Europe in July. The country's workdays on the day before and after are counted too, so zones
-- far from the home zone still get the right answer.
{% set home = var('home_timezone') %}
{% set start_h = var('workday_start_hour') %}
{% set end_h = var('workday_end_hour') %}

with seasons as (
    select 'winter' as season, date '{{ var("overlap_winter_date") }}' as day
    union all
    select 'summer', date '{{ var("overlap_summer_date") }}'
),

windows as (
    select
        c.country_code,
        c.country_name,
        tz.timezone,
        s.season,
        -- Local noon minus the same instant's UTC wall clock = the zone's UTC offset that day.
        extract(epoch from (s.day + time '12:00')
            - ((s.day + time '12:00') at time zone tz.timezone at time zone 'UTC')) / 3600.0 as utc_offset_h,
        (s.day + make_interval(hours => {{ start_h }})) at time zone '{{ home }}' as home_start,
        (s.day + make_interval(hours => {{ end_h }})) at time zone '{{ home }}' as home_end,
        s.day
    from {{ ref('country') }} c
    join {{ ref('country_timezones') }} tz using (country_code)
    cross join seasons s
),

overlap as (
    select
        w.country_code,
        w.season,
        sum(greatest(0, extract(epoch from
            least(w.home_end, (w.day + d.shift + make_interval(hours => {{ end_h }})) at time zone w.timezone)
            - greatest(w.home_start, (w.day + d.shift + make_interval(hours => {{ start_h }})) at time zone w.timezone)
        ))) / 3600.0 as overlap_h
    from windows w
    cross join (values (interval '-1 day'), (interval '0'), (interval '1 day')) as d(shift)
    group by w.country_code, w.season
)

select
    w.country_code,
    w.country_name,
    w.timezone,
    max(w.utc_offset_h) filter (where w.season = 'winter')::numeric(4, 2) as utc_offset_winter_h,
    max(w.utc_offset_h) filter (where w.season = 'summer')::numeric(4, 2) as utc_offset_summer_h,
    max(o.overlap_h) filter (where o.season = 'winter')::numeric(4, 2) as ph_overlap_winter_h,
    max(o.overlap_h) filter (where o.season = 'summer')::numeric(4, 2) as ph_overlap_summer_h
from windows w
join overlap o using (country_code, season)
group by w.country_code, w.country_name, w.timezone
