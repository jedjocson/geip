-- One row per indicator.
-- World Bank: from the newest file that lists it. The files have no unit field: use the seed
-- (indicator_units), else the text in parentheses in the name.
-- FRED: names come from the fred_indicators seed; units from indicator_units, else FRED's own
-- units text; frequency from the series metadata (assert_fred_series_are_consistent checks
-- every series of an indicator agrees).
with worldbank as (
    select distinct on (m.indicator_code)
        m.indicator_code,
        trim(m.indicator_name) as indicator_name,
        coalesce(u.unit, substring(m.indicator_name from '\(([^)]*)\)'), 'unknown') as unit,
        'annual' as frequency,
        'worldbank' as source,
        m.source_org,
        m.source_note
    from {{ source('raw', 'indicator_meta') }} m
    join {{ ref('stg_files') }} f using (file_id)
    left join {{ ref('indicator_units') }} u using (indicator_code)
    order by m.indicator_code, f.source_updated desc nulls last, m.file_id desc
),

fred as (
    select distinct on (m.indicator_code)
        m.indicator_code,
        i.indicator_name,
        coalesce(u.unit, s.units, 'unknown') as unit,
        lower(s.frequency) as frequency,
        'fred' as source,
        i.source_org,
        s.notes as source_note
    from {{ source('raw', 'fred_series') }} s
    join {{ ref('stg_files') }} f using (file_id)
    join {{ ref('fred_series') }} m using (series_id)
    join {{ ref('fred_indicators') }} i using (indicator_code)
    left join {{ ref('indicator_units') }} u using (indicator_code)
    order by m.indicator_code, f.source_updated desc nulls last, s.file_id desc
)

select * from worldbank
union all
select * from fred
