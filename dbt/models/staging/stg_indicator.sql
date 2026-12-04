-- One row per indicator from every source; unit from the indicator_units seed.
with named as (
    select indicator_code, indicator_name, source_note,
           'wto' as source, 'World Trade Organization' as source_org
    from {{ ref('stg_wto_indicator') }}
    union all
    select indicator_code, indicator_name, source_note,
           'eurostat' as source, 'Eurostat' as source_org
    from {{ ref('stg_eurostat_indicator') }}
    union all
    select indicator_code, indicator_name, source_note,
           'eurobarometer' as source, 'European Commission (Eurobarometer)' as source_org
    from {{ ref('stg_eurobarometer_indicator') }}
)

select
    n.indicator_code,
    n.indicator_name,
    coalesce(u.unit, 'unknown') as unit,
    'annual' as frequency,
    n.source,
    n.source_org,
    n.source_note
from named n
left join {{ ref('indicator_units') }} u using (indicator_code)
