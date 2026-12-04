-- Every value of every loaded download, numbered per country / indicator / year in load order
-- (downloads carry no publish date). The newest version is the current value; earlier ones are
-- what the source has since revised. Indicator codes are prefixed per source (WTO., ESTAT., EB.),
-- so versions never mix sources.
-- Seed-backed sources (Eurobarometer) have no download: file_id and ingested_at are NULL and each
-- value is its own single version; editing the seed overwrites it without keeping history.
with observations as (
    select file_id, country_code, indicator_code, year, value from {{ ref('stg_wto_observation') }}
    union all
    select file_id, country_code, indicator_code, year, value from {{ ref('stg_eurostat_observation') }}
),

numbered as (
    select
        o.file_id,
        o.country_code,
        o.indicator_code,
        o.year,
        o.value,
        f.ingested_at,
        row_number() over (
            partition by o.country_code, o.indicator_code, o.year
            order by o.file_id
        ) as version
    from observations o
    join {{ ref('stg_files') }} f using (file_id)
    union all
    select file_id, country_code, indicator_code, year, value, null, 1
    from {{ ref('stg_eurobarometer_observation') }}
)

select
    *,
    version = max(version) over (partition by country_code, indicator_code, year) as is_latest
from numbered
