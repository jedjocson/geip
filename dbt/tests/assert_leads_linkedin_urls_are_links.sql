-- The dashboard shows linkedin_url as a link: it must be an https:// LinkedIn address.
select pdl_id, linkedin_url
from {{ ref('mart_leads') }}
where linkedin_url !~* '^https://([a-z]+\.)?linkedin\.com/'
