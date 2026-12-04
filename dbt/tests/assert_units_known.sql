{{ config(severity='warn') }}
-- Indicators with no unit in the indicator_units seed.
select indicator_code, indicator_name from {{ ref('indicator') }}
where unit = 'unknown'
