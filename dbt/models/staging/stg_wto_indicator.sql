-- One row per WTO indicator code as built in stg_wto_observation, named from the newest
-- loaded download (the API rows carry the indicator, service/product and partner labels).
select distinct on (1)
    'WTO.' || o.indicator_code || '.' || o.product_code
        || coalesce('.' || p.country_code, '') as indicator_code,
    trim(o.indicator) || ' - ' || trim(o.product)
        || case when p.country_code is not null then ' - from ' || trim(o.partner_economy) else '' end
        as indicator_name,
    o.indicator_category as source_note
from {{ source('raw', 'wto_observations') }} o
join {{ ref('stg_files') }} f using (file_id)
left join {{ ref('wto_country_codes') }} p
    on p.wto_code = o.partner_economy_code and o.partner_economy_code <> '000'
where o.partner_economy_code in ('000' {%- for code in var('wto_partners') %}, '{{ code }}'{% endfor %})
  and o.frequency_code = 'A'
order by 1, o.file_id desc
