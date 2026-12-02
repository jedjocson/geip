-- One row per country / indicator / period, any frequency, with names and units joined in.
-- period_date is the first day of the period; period_label is '2025' (annual) or '2025-09'
-- (monthly) / '2025-Q3' (quarterly) for charts.
-- period_change compares with the previous period of the same frequency (previous month for
-- monthly data); yoy_* compare with the same period one year earlier. Both are NULL when
-- that row is missing.
with obs as (
    select
        o.*,
        case o.frequency
            when 'monthly' then interval '1 month'
            when 'quarterly' then interval '3 months'
            else interval '1 year'
        end as step
    from {{ ref('observation') }} o
)

select
    o.country_code,
    c.country_name,
    c.region,
    c.income_group,
    c.is_aggregate,
    o.indicator_code,
    i.indicator_name,
    i.unit,
    o.frequency,
    i.source,
    o.period_date,
    o.year,
    case o.frequency
        when 'monthly' then to_char(o.period_date, 'YYYY-MM')
        when 'quarterly' then to_char(o.period_date, 'YYYY-"Q"Q')
        else to_char(o.period_date, 'YYYY')
    end as period_label,
    o.value,
    o.value - p.value as period_change,
    o.value - y.value as yoy_change,
    (o.value - y.value) / nullif(y.value, 0) as yoy_pct_change,
    o.updated_at
from obs o
join {{ ref('country') }} c using (country_code)
join {{ ref('indicator') }} i using (indicator_code)
left join {{ ref('observation') }} p
    on p.country_code = o.country_code
   and p.indicator_code = o.indicator_code
   and p.period_date = o.period_date - o.step
left join {{ ref('observation') }} y
    on y.country_code = o.country_code
   and y.indicator_code = o.indicator_code
   and y.period_date = o.period_date - interval '1 year'
