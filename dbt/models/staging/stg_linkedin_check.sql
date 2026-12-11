-- The LinkedIn check (done by hand) in the newest saved version of datasources/pdl/linkedin_checks.csv.
with latest as (
    select file_id
    from {{ ref('stg_files') }}
    where source = 'linkedin_checks'
    order by modified_at desc, file_id desc
    limit 1
)

select
    pdl_id,
    linkedin_page,
    nullif(website_on_linkedin, '') as website_on_linkedin,
    last_activity,
    employees_on_linkedin,
    notes,
    checked_by,
    checked_at,
    file_id
from {{ source('raw', 'linkedin_checks') }}
join latest using (file_id)
