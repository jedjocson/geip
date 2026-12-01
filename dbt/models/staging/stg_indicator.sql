select
    indicator_code,
    indicator_name,
    unit,
    frequency,
    source,
    source_org,
    source_note
from {{ source('core', 'indicator') }}
