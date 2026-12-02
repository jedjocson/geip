{{ config(severity='warn') }}
-- Indicators ingest.py could not assign a unit to.
select indicator_code, indicator_name from {{ ref('indicator') }}
where unit = 'unknown'
