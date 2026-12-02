-- Previous values: a row each time a newer file changed a value an earlier file had published.
with changes as (
    select
        country_code,
        indicator_code,
        period_date,
        year,
        lag(value) over w as old_value,
        value as new_value,
        lag(file_id) over w as old_file_id,
        file_id as new_file_id,
        ingested_at as changed_at
    from {{ ref('stg_observation_version') }}
    window w as (partition by country_code, indicator_code, period_date order by version)
)

select c.*
from changes c
join {{ ref('observation') }} o using (country_code, indicator_code, period_date)
where c.old_value is distinct from c.new_value
  and c.old_file_id is not null
