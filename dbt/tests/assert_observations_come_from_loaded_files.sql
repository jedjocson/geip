-- Reconciliation: every current observation must trace back to a successfully loaded file.
select o.country_code, o.indicator_code, o.year, f.status
from {{ ref('stg_observation') }} o
join {{ source('raw', 'files') }} f using (file_id)
where f.status <> 'loaded'
