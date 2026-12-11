-- The newest Firecrawl scrape per company (fetch_firecrawl.py): the website it is for, its home page's
-- HTTP status (or, if Firecrawl couldn't load it, its error code, e.g. SCRAPE_DNS_RESOLUTION_ERROR when
-- the domain doesn't exist), and the whole saved file.
select distinct on (r.pdl_id)
    r.pdl_id,
    r.website,
    case when r.response -> 'pages' -> 0 -> 'response' -> 'data' -> 'metadata' ->> 'statusCode' ~ '^\d{3}$'
         then (r.response -> 'pages' -> 0 -> 'response' -> 'data' -> 'metadata' ->> 'statusCode')::integer
    end as home_status,
    r.response -> 'pages' -> 0 -> 'response' ->> 'code' as home_error,
    r.response,
    f.modified_at as scraped_at,
    r.file_id
from {{ source('raw', 'firecrawl_results') }} r
join {{ ref('stg_files') }} f using (file_id)
order by r.pdl_id, f.modified_at desc, r.file_id desc
