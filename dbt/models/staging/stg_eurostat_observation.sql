-- Eurostat values in the same shape as stg_wto_observation: ISO3 country, one indicator code
-- per Eurostat series (see the eurostat_indicator_code macro), annual values in the published
-- unit (tin00098: % of individuals; isoc_bde15ag: % of gross value added; isoc_eb_ain2: % of
-- enterprises; all 0-100; lc_lci_lev: euros per hour, and the non-wage share in %).
-- Rows without a numeric value are dropped.
select
    o.file_id,
    c.country_code,
    {{ eurostat_indicator_code('o') }} as indicator_code,
    o.time_period::integer as year,  -- annual periods are 'YYYY'
    o.obs_value as value
from {{ source('raw', 'eurostat_observations') }} o
join {{ ref('stg_files') }} f using (file_id)
join {{ ref('eurostat_country_codes') }} c on c.geo = o.geo
where o.freq = 'A'
  and o.obs_value is not null
