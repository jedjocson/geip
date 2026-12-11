-- One row per company in the newest PDL list, with the LinkedIn check done by hand (NULLs until
-- someone checks it) and when SerpApi last searched it.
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
    l.linkedin_page,
    l.website_on_linkedin,
    l.last_activity,
    l.employees_on_linkedin,
    l.notes as linkedin_notes,
    l.checked_by as linkedin_checked_by,
    l.checked_at as linkedin_checked_at,
    s.searched_at
from {{ ref('stg_pdl_company') }} c
left join {{ ref('stg_linkedin_check') }} l using (pdl_id)
left join (
    select pdl_id, max(fetched_at) as searched_at from {{ ref('stg_serpapi_result') }} group by pdl_id
) s using (pdl_id)
