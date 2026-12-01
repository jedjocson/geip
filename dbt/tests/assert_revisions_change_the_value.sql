select * from {{ ref('stg_observation_revision') }}
where old_value = new_value
