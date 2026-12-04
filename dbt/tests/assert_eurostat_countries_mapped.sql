-- Every Eurostat geo in a loaded download must have an ISO3 code in the eurostat_country_codes
-- seed; otherwise stg_eurostat_observation would silently drop its rows. Aggregates (EU27_2020,
-- EA20, ...) are deliberately not in the seed, so don't request them in fetch_eurostat.py.
select distinct o.geo, o.geo_label
from {{ source('raw', 'eurostat_observations') }} o
join {{ ref('stg_files') }} f using (file_id)
left join {{ ref('eurostat_country_codes') }} c on c.geo = o.geo
where c.geo is null
