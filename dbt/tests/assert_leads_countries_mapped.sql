-- Every PDL company's country must be in the pdl_countries seed (else it has no ISO3 code, and
-- fetch_serpapi.py can't search it).
select pdl_id, pdl_country
from {{ ref('stg_pdl_company') }}
where country_code is null
