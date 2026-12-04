-- Successfully loaded downloads. Everything downstream ignores pending and failed ones.
select file_id, source, path, sha256, ingested_at
from {{ source('raw', 'files') }}
where status = 'loaded'
