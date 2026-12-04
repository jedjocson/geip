-- Reconciliation: a loaded download's rows_loaded can never exceed rows_parsed, and a loaded
-- download must have its raw rows preserved.
select f.file_id, f.rows_parsed, f.rows_loaded, count(r.*) as raw_rows
from {{ source('raw', 'files') }} f
left join {{ source('raw', 'wto_observations') }} r using (file_id)
where f.status = 'loaded'
group by f.file_id, f.rows_parsed, f.rows_loaded
having f.rows_loaded > f.rows_parsed or count(r.*) <> f.rows_parsed
