select
    country_code::text as country_code,
    indicator_code,
    year,
    value,
    file_id,
    updated_at
from {{ source('core', 'observation') }}
