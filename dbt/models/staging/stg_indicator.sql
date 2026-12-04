-- One row per indicator, named in stg_wto_indicator; unit from the indicator_units seed.
select
    w.indicator_code,
    w.indicator_name,
    coalesce(u.unit, 'unknown') as unit,
    'annual' as frequency,
    'wto' as source,
    'World Trade Organization' as source_org,
    w.source_note
from {{ ref('stg_wto_indicator') }} w
left join {{ ref('indicator_units') }} u using (indicator_code)
