-- Every loaded FRED series must map to a known (World Bank) country code.
select distinct m.series_id, m.country_code
from {{ source('raw', 'fred_series') }} s
join {{ ref('stg_files') }} f using (file_id)
join {{ ref('fred_series') }} m using (series_id)
left join {{ ref('country') }} c using (country_code)
where c.country_code is null
