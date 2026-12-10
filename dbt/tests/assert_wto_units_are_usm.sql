-- stg_wto_observation multiplies WTO values by 1e6, which is only right for million US$.
select distinct o.indicator_code, o.unit_code, o.unit
from {{ source('raw', 'wto_observations') }} o
join {{ ref('stg_files') }} f using (file_id)
where o.partner_economy_code in ('000' {%- for code in var('wto_partners') %}, '{{ code }}'{% endfor %})
  and o.frequency_code = 'A'
  and o.unit_code is distinct from 'USM'
