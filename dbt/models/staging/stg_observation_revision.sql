select
    country_code::text as country_code,
    indicator_code,
    year,
    old_value,
    new_value,
    new_value - old_value as change,
    old_file_id,
    new_file_id,
    changed_at
from {{ source('core', 'observation_history') }}
