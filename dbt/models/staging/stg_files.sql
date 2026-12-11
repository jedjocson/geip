-- Successfully loaded downloads. Everything downstream ignores pending and failed ones.
-- modified_at is set for the lead files only (ingest_leads.py): when the file was saved on disk.
select file_id, source, path, sha256, ingested_at, modified_at
from {{ source('raw', 'files') }}
where status = 'loaded'
