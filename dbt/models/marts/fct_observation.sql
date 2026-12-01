-- Current value per country / indicator / year with its labels and source date.
-- The same shape the Streamlit dashboard queries.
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
    f.source_updated,
    o.updated_at
from {{ ref('stg_observation') }} o
join {{ ref('stg_country') }}   c using (country_code)
join {{ ref('stg_indicator') }} i using (indicator_code)
join {{ source('raw', 'files') }} f on f.file_id = o.file_id
