-- Reconciliation: a loaded file's rows_loaded can never exceed rows_parsed, and a loaded
-- file must have its raw observations preserved (World Bank or FRED, by source).
with raw_rows as (
    select file_id, count(*) as n from {{ source('raw', 'observations') }} group by file_id
    union all
    select file_id, count(*) from {{ source('raw', 'fred_observations') }} group by file_id
)

select f.file_id, f.source, f.rows_parsed, f.rows_loaded, coalesce(sum(r.n), 0) as raw_rows
from {{ source('raw', 'files') }} f
left join raw_rows r using (file_id)
where f.status = 'loaded'
group by f.file_id, f.source, f.rows_parsed, f.rows_loaded
having f.rows_loaded > f.rows_parsed or coalesce(sum(r.n), 0) <> f.rows_parsed
