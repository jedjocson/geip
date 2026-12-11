-- The newest SerpApi response per company and endpoint (search, maps), with when it was fetched.
select distinct on (r.pdl_id, r.endpoint)
    r.pdl_id,
    r.endpoint,
    r.response,
    f.modified_at as fetched_at,
    r.file_id
from {{ source('raw', 'serpapi_results') }} r
join {{ ref('stg_files') }} f using (file_id)
order by r.pdl_id, r.endpoint, f.modified_at desc, r.file_id desc
