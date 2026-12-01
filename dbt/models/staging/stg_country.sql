-- One row per country, from the newest file that lists it.
select distinct on (m.country_code)
    m.country_code,
    trim(m.table_name) as country_name,
    nullif(trim(m.region), '') as region,
    nullif(trim(m.income_group), '') as income_group,
    -- World Bank aggregates (World, regions, income groups) have no region.
    nullif(trim(m.region), '') is null as is_aggregate
from {{ source('raw', 'country_meta') }} m
join {{ ref('stg_files') }} f using (file_id)
order by m.country_code, f.source_updated desc nulls last, m.file_id desc
