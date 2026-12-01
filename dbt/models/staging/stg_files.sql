-- Successfully loaded source files. Everything downstream ignores pending and failed ones.
select file_id, source, path, sha256, source_updated, ingested_at
from {{ source('raw', 'files') }}
where status = 'loaded'
