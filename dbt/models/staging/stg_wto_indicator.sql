-- One row per WTO indicator code as built in stg_wto_observation, named from the newest
-- loaded download (the API rows carry the indicator and service/product labels).
select distinct on (1)
    'WTO.' || o.indicator_code || '.' || o.product_code as indicator_code,
    trim(o.indicator) || ' - ' || trim(o.product) as indicator_name,
    o.indicator_category as source_note
from {{ source('raw', 'wto_observations') }} o
join {{ ref('stg_files') }} f using (file_id)
where o.partner_economy_code = '000'
  and o.frequency_code = 'A'
order by 1, o.file_id desc
