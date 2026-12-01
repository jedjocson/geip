select country_code from {{ ref('country') }}
where country_code !~ '^[A-Z0-9]{3}$'
