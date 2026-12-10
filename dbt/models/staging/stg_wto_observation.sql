-- WTO values in the shape of raw.observations: ISO3 country, one indicator code per
-- WTO indicator + service/product (+ partner ISO3 for bilateral flows), annual values in US$
-- (WTO publishes million US$). Partner World keeps the plain code (WTO.BAT_BV_M.SI); the
-- partners in var wto_partners get a suffix (WTO.BAT_BV_M.SI.PHL). Other partners and rows
-- without a numeric value are dropped.
select
    o.file_id,
    c.country_code,
    'WTO.' || o.indicator_code || '.' || o.product_code
        || coalesce('.' || p.country_code, '') as indicator_code,
    o.year,
    o.value * 1e6 as value  -- unit_code USM, checked by assert_wto_units_are_usm
from {{ source('raw', 'wto_observations') }} o
join {{ ref('stg_files') }} f using (file_id)
join {{ ref('wto_country_codes') }} c on c.wto_code = o.reporting_economy_code
left join {{ ref('wto_country_codes') }} p
    on p.wto_code = o.partner_economy_code and o.partner_economy_code <> '000'
where o.partner_economy_code in ('000' {%- for code in var('wto_partners') %}, '{{ code }}'{% endfor %})
  and o.frequency_code = 'A'
  and o.value is not null
