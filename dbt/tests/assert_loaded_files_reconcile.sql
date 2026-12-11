-- Reconciliation: a loaded download's rows_loaded can never exceed rows_parsed, and a loaded
-- download must have its raw rows preserved (in the raw table of its source).
with raw_rows as (
    select file_id, count(*) as n from {{ source('raw', 'wto_observations') }} group by 1
    union all
    select file_id, count(*) from {{ source('raw', 'eurostat_observations') }} group by 1
    union all
    select file_id, count(*) from {{ source('raw', 'pdl_companies') }} group by 1
    union all
    select file_id, count(*) from {{ source('raw', 'serpapi_results') }} group by 1
    union all
    select file_id, count(*) from {{ source('raw', 'firecrawl_results') }} group by 1
)

select f.file_id, f.source, f.rows_parsed, f.rows_loaded, coalesce(sum(r.n), 0) as raw_rows
from {{ source('raw', 'files') }} f
left join raw_rows r using (file_id)
where f.status = 'loaded'
group by f.file_id, f.source, f.rows_parsed, f.rows_loaded
having f.rows_loaded > f.rows_parsed or coalesce(sum(r.n), 0) <> f.rows_parsed
