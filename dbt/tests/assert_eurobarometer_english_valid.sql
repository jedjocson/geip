-- Rows of the eurobarometer_english_2023 seed that are wrong: a country code with no ISO3 in
-- eurostat_country_codes, a duplicated country, or a percentage outside 0-100.
select e.country_code, e.country, 'unmapped country_code' as problem
from {{ ref('eurobarometer_english_2023') }} e
left join {{ ref('eurostat_country_codes') }} c on c.geo = e.country_code
where c.geo is null

union all

select country_code, min(country), 'duplicate country_code'
from {{ ref('eurobarometer_english_2023') }}
group by country_code
having count(*) > 1

union all

select country_code, country, 'percentage out of range'
from {{ ref('eurobarometer_english_2023') }}
where least(total_english_pct, mother_tongue_pct, other_language_pct) < 0
    or greatest(total_english_pct, mother_tongue_pct, other_language_pct) > 100
