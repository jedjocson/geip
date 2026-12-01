-- One row per country / indicator / year, with names and units already joined in.
-- yoy_* compare with the row for year - 1: NULL for the first year or after a gap.
select
    o.country_code,
    c.country_name,
    c.region,
    c.income_group,
    c.is_aggregate,
    o.indicator_code,
    i.indicator_name,
    i.unit,
    i.frequency,
    o.year,
    o.value,
    o.value - p.value as yoy_change,
    (o.value - p.value) / nullif(p.value, 0) as yoy_pct_change,
    o.updated_at
from {{ ref('observation') }} o
join {{ ref('country') }} c using (country_code)
join {{ ref('indicator') }} i using (indicator_code)
left join {{ ref('observation') }} p
    on p.country_code = o.country_code
   and p.indicator_code = o.indicator_code
   and p.year = o.year - 1
