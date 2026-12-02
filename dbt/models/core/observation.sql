-- Current value per country / indicator / period for the selected countries and years.
-- A period is period_date (first day of the period) at the indicator's frequency: annual for
-- the World Bank, monthly for the FRED series. year is the calendar year of period_date.
-- Selection comes from the dbt vars: countries, start_year, end_year, years (dbt_project.yml);
-- a monthly value is kept when its year is in the window. Without end_year, each frequency
-- ends at its own latest year, so monthly data reaching into this year doesn't push the
-- annual window forward past the last year the World Bank has published.
{% set countries = var('countries') %}
{% set end_year = var('end_year') %}
{% set start_year = var('start_year') %}

with bounds as (
    select frequency, coalesce({{ end_year if end_year else 'null' }}, max(year)) as end_year
    from {{ ref('stg_observation_version') }}
    group by frequency
),

yrs as (
    select
        frequency,
        coalesce({{ start_year if start_year else 'null' }}, end_year - {{ var('years') }} + 1) as start_year,
        end_year
    from bounds
)

select
    v.country_code,
    v.indicator_code,
    frequency,
    v.period_date,
    v.year,
    v.value,
    v.file_id,
    v.ingested_at as updated_at
from {{ ref('stg_observation_version') }} v
join {{ ref('stg_country') }} c using (country_code)
join yrs using (frequency)
where v.is_latest
  and v.year between yrs.start_year and yrs.end_year
  {% if countries %}
  and v.country_code in ({{ "'" ~ countries | join("', '") ~ "'" }})
  {% else %}
  and not c.is_aggregate
  {% endif %}
