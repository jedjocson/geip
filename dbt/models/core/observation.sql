-- Current value per country / indicator / year for the selected countries and years.
-- Selection comes from the dbt vars: countries, start_year, end_year, years (dbt_project.yml).
{% set countries = var('countries') %}
{% set end_year = var('end_year') %}
{% set start_year = var('start_year') %}

with bounds as (
    select coalesce({{ end_year if end_year else 'null' }}, max(year)) as end_year
    from {{ ref('stg_observation_version') }}
),

yrs as (
    select
        coalesce({{ start_year if start_year else 'null' }}, end_year - {{ var('years') }} + 1) as start_year,
        end_year
    from bounds
)

select
    v.country_code,
    v.indicator_code,
    v.year,
    v.value,
    v.file_id,
    v.ingested_at as updated_at
from {{ ref('stg_observation_version') }} v
join {{ ref('stg_country') }} c using (country_code)
cross join yrs
where v.is_latest
  and v.year between yrs.start_year and yrs.end_year
  {% if countries %}
  and v.country_code in ({{ "'" ~ countries | join("', '") ~ "'" }})
  {% else %}
  and not c.is_aggregate
  {% endif %}
