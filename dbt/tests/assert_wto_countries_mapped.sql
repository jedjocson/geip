-- Every WTO reporting economy in a loaded download must have an ISO3 code in the
-- wto_country_codes seed; otherwise stg_wto_observation would silently drop its rows.
select distinct o.reporting_economy_code, o.reporting_economy
from {{ source('raw', 'wto_observations') }} o
join {{ ref('stg_files') }} f using (file_id)
left join {{ ref('wto_country_codes') }} c on c.wto_code = o.reporting_economy_code
where c.wto_code is null
