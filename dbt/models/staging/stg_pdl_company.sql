-- The companies in the newest loaded version of datasources/pdl/companies.csv, with ISO3 country,
-- a clickable LinkedIn URL and the name key used to match search results (macro name_key).
with latest as (
    select file_id
    from {{ ref('stg_files') }}
    where source = 'pdl'
    order by modified_at desc, file_id desc
    limit 1
)

select
    c.id as pdl_id,
    c.name as company_name,
    {{ name_key('c.name') }} as name_key,
    c.website as pdl_website,
    case
        when c.linkedin_url ~* '^https?://' then c.linkedin_url
        when c.linkedin_url is not null then 'https://' || c.linkedin_url
    end as linkedin_url,
    c.industry,
    c.size,
    case when c.founded ~ '^\d{4}$' then c.founded::integer end as founded,
    lower(c.country) as pdl_country,
    k.country_code,
    c.file_id
from {{ source('raw', 'pdl_companies') }} c
join latest using (file_id)
left join {{ ref('pdl_countries') }} k on k.pdl_country = lower(c.country)
