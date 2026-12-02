-- Every value of every loaded file, from both sources, numbered per country / indicator /
-- period in the order the files were published (source date, then load order). The newest
-- version is the current value; earlier ones are what the source has since revised.
--
-- A period is identified by period_date, the first day of the period: 2025-01-01 is the year
-- 2025 for annual data and January 2025 for monthly data. frequency says which.
with worldbank as (
    select
        o.file_id,
        o.country_code,
        o.indicator_code,
        make_date(o.year, 1, 1) as period_date,
        'annual' as frequency,
        o.value
    from {{ source('raw', 'observations') }} o
),

-- FRED series are per country; the seed maps each one to a country and an indicator.
-- Series not listed in the seed are left out (see assert_fred_series_are_mapped).
fred as (
    select
        o.file_id,
        m.country_code,
        m.indicator_code,
        o.obs_date as period_date,
        lower(s.frequency) as frequency,
        o.value
    from {{ source('raw', 'fred_observations') }} o
    join {{ source('raw', 'fred_series') }} s using (file_id)
    join {{ ref('fred_series') }} m on m.series_id = o.series_id
),

numbered as (
    select
        v.file_id,
        v.country_code,
        v.indicator_code,
        v.period_date,
        extract(year from v.period_date)::int as year,
        v.frequency,
        v.value,
        f.source,
        f.ingested_at,
        row_number() over (
            partition by v.country_code, v.indicator_code, v.period_date
            order by f.source_updated nulls first, v.file_id
        ) as version
    from (select * from worldbank union all select * from fred) v
    join {{ ref('stg_files') }} f using (file_id)
)

select
    *,
    version = max(version) over (partition by country_code, indicator_code, period_date) as is_latest
from numbered
