-- Hourly labour costs (lc_lci_lev, unit EUR per hour in the indicator_units seed) must be positive
-- and below 200 euros: the highest country averages are well under 100.
select o.country_code, o.indicator_code, o.year, o.value
from {{ ref('observation') }} o
join {{ ref('indicator') }} i using (indicator_code)
where i.source = 'eurostat'
    and i.unit = 'EUR per hour'
    and (o.value <= 0 or o.value >= 200)
