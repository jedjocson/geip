-- One row per economy that reports in a loaded WTO download, with its ISO3 code and name
-- from the wto_country_codes seed. WTO groupings (World, EU, ...) have no ISO3 code and are
-- not in the seed, so only countries appear here.
select distinct
    c.country_code,
    c.wto_name as country_name
from {{ source('raw', 'wto_observations') }} o
join {{ ref('stg_files') }} f using (file_id)
join {{ ref('wto_country_codes') }} c on c.wto_code = o.reporting_economy_code
