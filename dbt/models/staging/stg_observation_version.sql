-- Every value of every loaded download, numbered per country / indicator / year in load order
-- (WTO downloads carry no publish date). The newest version is the current value; earlier
-- ones are what the WTO has since revised.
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
            order by o.file_id
        ) as version
    from {{ ref('stg_wto_observation') }} o
    join {{ ref('stg_files') }} f using (file_id)
)

select
    *,
    version = max(version) over (partition by country_code, indicator_code, year) as is_latest
from numbered
