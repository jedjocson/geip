-- One row per country that reports in a loaded download of any source, with its ISO3 code.
-- The name comes from the wto_country_codes seed if the country is in the WTO data, else from
-- eurostat_country_codes. Groupings (World, EU, EU27_2020, ...) are not in the seeds, so only
-- countries appear here.
with named as (
    select distinct c.country_code, c.wto_name as country_name, 1 as preference
    from {{ source('raw', 'wto_observations') }} o
    join {{ ref('stg_files') }} f using (file_id)
    join {{ ref('wto_country_codes') }} c on c.wto_code = o.reporting_economy_code
    union all
    select distinct c.country_code, c.eurostat_name, 2
    from {{ source('raw', 'eurostat_observations') }} o
    join {{ ref('stg_files') }} f using (file_id)
    join {{ ref('eurostat_country_codes') }} c on c.geo = o.geo
    union all
    select distinct c.country_code, c.eurostat_name, 3
    from {{ ref('eurobarometer_english_2023') }} e
    join {{ ref('eurostat_country_codes') }} c on c.geo = e.country_code
)

select distinct on (country_code) country_code, country_name
from named
order by country_code, preference
