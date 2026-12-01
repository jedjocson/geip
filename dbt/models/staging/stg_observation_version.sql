-- Every value of every loaded file, numbered per country / indicator / year in the order the
-- files were published (source date, then load order). The newest version is the current
-- value; earlier ones are what the source has since revised.
with numbered as (
    select
        o.file_id,
        o.country_code,
        o.indicator_code,
        o.year,
        o.value,
        f.ingested_at,
        row_number() over (
            partition by o.country_code, o.indicator_code, o.year
            order by f.source_updated nulls first, o.file_id
        ) as version
    from {{ source('raw', 'observations') }} o
    join {{ ref('stg_files') }} f using (file_id)
)

select
    *,
    version = max(version) over (partition by country_code, indicator_code, year) as is_latest
from numbered
