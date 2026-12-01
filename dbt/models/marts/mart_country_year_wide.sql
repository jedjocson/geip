-- One row per country / year, one column per indicator. New indicators need a column here.
-- gdp_per_capita is NULL when GDP or population is missing (or population is 0).
with pivoted as (
    select
        country_code,
        year,
        max(value) filter (where indicator_code = 'NY.GDP.MKTP.CD') as gdp_usd,
        max(value) filter (where indicator_code = 'SP.POP.TOTL') as population,
        max(value) filter (where indicator_code = 'FP.CPI.TOTL.ZG') as inflation_pct,
        max(value) filter (where indicator_code = 'SL.UEM.TOTL.ZS') as unemployment_pct
    from {{ ref('observation') }}
    group by country_code, year
)

select
    p.country_code,
    c.country_name,
    c.region,
    c.income_group,
    c.is_aggregate,
    p.year,
    p.gdp_usd,
    p.population,
    p.gdp_usd / nullif(p.population, 0) as gdp_per_capita,
    p.inflation_pct,
    p.unemployment_pct
from pivoted p
join {{ ref('country') }} c using (country_code)
