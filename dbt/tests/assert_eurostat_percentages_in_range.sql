-- Eurostat percentage indicators (unit PC_* in the code, or a % unit in the indicator_units seed)
-- must be between 0 and 100.
select o.country_code, o.indicator_code, o.year, o.value
from {{ ref('observation') }} o
join {{ ref('indicator') }} i using (indicator_code)
where i.source = 'eurostat'
    and (o.indicator_code like 'ESTAT.%.PC\_%' or i.unit like '\%%')
    and (o.value < 0 or o.value > 100)
