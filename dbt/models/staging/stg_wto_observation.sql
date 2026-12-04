-- WTO values in the shape of raw.observations: ISO3 country, one indicator code per
-- WTO indicator + service/product, annual values in US$ (WTO publishes million US$).
-- Only flows with the World as partner; rows without a numeric value are dropped.
select
    o.file_id,
    c.country_code,
    'WTO.' || o.indicator_code || '.' || o.product_code as indicator_code,
    o.year,
    o.value * 1e6 as value  -- unit_code USM, checked by assert_wto_units_are_usm
from {{ source('raw', 'wto_observations') }} o
join {{ ref('stg_files') }} f using (file_id)
join {{ ref('wto_country_codes') }} c on c.wto_code = o.reporting_economy_code
where o.partner_economy_code = '000'
  and o.frequency_code = 'A'
  and o.value is not null
