-- One row per indicator code built in stg_eurobarometer_observation.
select distinct on (1)
    'EB.ENGLISH.' || measure || '.PC_RESP' as indicator_code,
    indicator_name,
    source || ' (' || survey_year || ')' as source_note
from {{ ref('eurobarometer_english_2023') }}
cross join (values
    ('TOTAL', 'Speaks English - mother tongue or other language'),
    ('MOTHER_TONGUE', 'Speaks English - as mother tongue'),
    ('FOREIGN', 'Speaks English - as a language other than mother tongue')
) as m(measure, indicator_name)
order by 1, survey_year desc
