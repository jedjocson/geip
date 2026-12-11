-- One row per company in the newest PDL list, and when SerpApi last searched it.
select
    c.pdl_id,
    c.company_name,
    c.country_code,
    c.pdl_country,
    c.industry,
    c.size,
    c.founded,
    c.pdl_website,
    c.linkedin_url,
    s.searched_at
from {{ ref('stg_pdl_company') }} c
left join (
    select pdl_id, max(fetched_at) as searched_at from {{ ref('stg_serpapi_result') }} group by pdl_id
) s using (pdl_id)
