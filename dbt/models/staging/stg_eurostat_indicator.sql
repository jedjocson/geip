-- One row per Eurostat indicator code as built in stg_eurostat_observation, named from the
-- newest loaded download (the SDMX-CSV carries the English labels of every dimension).
select distinct on (1)
    'ESTAT.' || o.indic_is || '.' || o.ind_type || '.' || o.unit as indicator_code,
    trim(o.indic_is_label) || ' - ' || trim(o.ind_type_label) || ' (' || trim(o.unit_label) || ')' as indicator_name,
    trim(o.structure_name) || ' [' || o.structure_id || ']' as source_note
from {{ source('raw', 'eurostat_observations') }} o
join {{ ref('stg_files') }} f using (file_id)
where o.freq = 'A'
order by 1, o.file_id desc
