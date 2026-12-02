-- Every loaded FRED series must be in seeds/fred_series.csv, or its values would be silently
-- left out of core.observation.
select distinct s.series_id
from {{ source('raw', 'fred_series') }} s
join {{ ref('stg_files') }} f using (file_id)
left join {{ ref('fred_series') }} m using (series_id)
where m.series_id is null
