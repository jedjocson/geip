select * from {{ ref('observation_history') }}
where old_value = new_value
