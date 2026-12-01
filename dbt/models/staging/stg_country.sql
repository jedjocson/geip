select
    country_code::text as country_code,
    country_name,
    region,
    income_group,
    is_aggregate
from {{ source('core', 'country') }}
