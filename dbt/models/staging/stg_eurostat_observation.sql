-- Eurostat values in the same shape as stg_wto_observation: ISO3 country, one indicator code
-- per Eurostat indicator / individual type / unit, annual values in the published unit
-- (tin00098: percentage of individuals, 0-100). Rows without a numeric value are dropped.
select
    o.file_id,
    c.country_code,
    'ESTAT.' || o.indic_is || '.' || o.ind_type || '.' || o.unit as indicator_code,
    o.time_period::integer as year,  -- annual periods are 'YYYY'
    o.obs_value as value
from {{ source('raw', 'eurostat_observations') }} o
join {{ ref('stg_files') }} f using (file_id)
join {{ ref('eurostat_country_codes') }} c on c.geo = o.geo
where o.freq = 'A'
  and o.obs_value is not null
