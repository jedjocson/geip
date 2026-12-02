{{ config(severity='warn') }}
-- Cross-source check: the yearly average of FRED's monthly unemployment rate (OECD,
-- harmonised) should be close to the World Bank's annual rate (ILO modeled estimate) for the
-- same country and year. The definitions differ slightly, so this warns rather than fails,
-- and only on gaps larger than 1 percentage point over full years (12 months).
with fred as (
    select country_code, year, avg(value) as fred_avg
    from {{ ref('observation') }}
    where indicator_code = 'LRHUTTTT'
    group by 1, 2
    having count(*) = 12
)

select f.country_code, f.year, round(f.fred_avg::numeric, 2) as fred_avg,
       round(w.value::numeric, 2) as worldbank, round((f.fred_avg - w.value)::numeric, 2) as diff
from fred f
join {{ ref('observation') }} w
  on w.country_code = f.country_code and w.year = f.year and w.indicator_code = 'SL.UEM.TOTL.ZS'
where abs(f.fred_avg - w.value) > 1.0
