-- One row per Eurostat indicator code as built in stg_eurostat_observation, named from the
-- newest loaded download (the SDMX-CSV carries the English labels of every dimension).
select distinct on (1)
    {{ eurostat_indicator_code('o') }} as indicator_code,
    case
        when o.lcstruct is not null  -- not unit_label: Eurostat files the non-wage share (a %) under EUR
            then trim(o.structure_name) || ' - ' || trim(o.lcstruct_label) || ', ' || trim(o.nace_r2_label)
        when o.size_emp is not null
            then trim(o.indic_is_label) || ' - ' || trim(o.size_emp_label) || ', ' || trim(o.nace_r2_label)
                 || ' (' || trim(o.unit_label) || ')'
        when o.nace_r2 is not null
            then trim(o.structure_name) || ' - ' || trim(o.nace_r2_label)
        else trim(o.indic_is_label) || ' - ' || trim(o.ind_type_label) || ' (' || trim(o.unit_label) || ')'
    end as indicator_name,
    trim(o.structure_name) || ' [' || o.structure_id || ']' as source_note
from {{ source('raw', 'eurostat_observations') }} o
join {{ ref('stg_files') }} f using (file_id)
where o.freq = 'A'
order by 1, o.file_id desc
