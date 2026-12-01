-- Observations a source has revised, with the previous and the new value.
select
    r.country_code,
    c.country_name,
    r.indicator_code,
    i.indicator_name,
    i.unit,
    r.year,
    r.old_value,
    r.new_value,
    r.change,
    case when r.old_value <> 0 then r.change / abs(r.old_value) * 100 end as pct_change,
    r.changed_at
from {{ ref('stg_observation_revision') }} r
join {{ ref('stg_country') }}   c using (country_code)
join {{ ref('stg_indicator') }} i using (indicator_code)
