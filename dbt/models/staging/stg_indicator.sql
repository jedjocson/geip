-- One row per indicator, from the newest file that lists it. The World Bank files have no
-- unit field: use the seed (indicator_units), else the text in parentheses in the name.
select distinct on (m.indicator_code)
    m.indicator_code,
    trim(m.indicator_name) as indicator_name,
    coalesce(u.unit, substring(m.indicator_name from '\(([^)]*)\)'), 'unknown') as unit,
    'annual' as frequency,
    'worldbank' as source,
    m.source_org,
    m.source_note
from {{ source('raw', 'indicator_meta') }} m
join {{ ref('stg_files') }} f using (file_id)
left join {{ ref('indicator_units') }} u using (indicator_code)
order by m.indicator_code, f.source_updated desc nulls last, m.file_id desc
