-- Eurobarometer English-speaking shares in the same shape as stg_wto_observation: ISO3 country,
-- one indicator code per measure, survey year, % of respondents (0-100). The data is the
-- hand-maintained eurobarometer_english_2023 seed, not a download, so file_id is NULL.
with measures as (
    select country_code as geo, survey_year, 'TOTAL' as measure, total_english_pct as value
    from {{ ref('eurobarometer_english_2023') }}
    union all
    select country_code, survey_year, 'MOTHER_TONGUE', mother_tongue_pct
    from {{ ref('eurobarometer_english_2023') }}
    union all
    select country_code, survey_year, 'FOREIGN', other_language_pct
    from {{ ref('eurobarometer_english_2023') }}
)

select
    null::integer as file_id,
    c.country_code,
    'EB.ENGLISH.' || m.measure || '.PC_RESP' as indicator_code,
    m.survey_year as year,
    m.value
from measures m
join {{ ref('eurostat_country_codes') }} c on c.geo = m.geo
where m.value is not null
