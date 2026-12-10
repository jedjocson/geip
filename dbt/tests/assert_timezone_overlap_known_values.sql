-- Spot checks against hand-worked answers for a 9-5 Manila (UTC+8, no DST) workday: Germany
-- CET/CEST 1 h / 2 h, UK GMT/BST 0 h / 1 h, Türkiye UTC+3 all year 3 h / 3 h. Catches a sign
-- flip in the offset maths. Only applies with the default vars and to countries in the data.
{% if var('home_timezone') == 'Asia/Manila' and var('workday_start_hour') == 9 and var('workday_end_hour') == 17 %}
select m.country_code, m.ph_overlap_winter_h, m.ph_overlap_summer_h, e.winter, e.summer
from {{ ref('mart_country_timezone_overlap') }} m
join (values ('DEU', 1, 2), ('GBR', 0, 1), ('TUR', 3, 3)) as e(country_code, winter, summer)
    using (country_code)
where m.ph_overlap_winter_h <> e.winter or m.ph_overlap_summer_h <> e.summer
{% else %}
select 1 where false
{% endif %}
