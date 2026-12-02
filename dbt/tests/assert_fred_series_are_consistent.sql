-- All series mapped to one indicator must share FRED's units and frequency, e.g. no monthly
-- series mixed with a quarterly one, or a percent with an index. Uses each series' newest file.
with latest as (
    select distinct on (s.series_id) s.series_id, s.units, s.frequency
    from {{ source('raw', 'fred_series') }} s
    join {{ ref('stg_files') }} f using (file_id)
    order by s.series_id, f.source_updated desc nulls last, s.file_id desc
)

select m.indicator_code, count(distinct l.units) as units, count(distinct l.frequency) as frequencies
from latest l
join {{ ref('fred_series') }} m using (series_id)
group by m.indicator_code
having count(distinct l.units) > 1 or count(distinct l.frequency) > 1
