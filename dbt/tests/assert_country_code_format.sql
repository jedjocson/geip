select country_code from {{ ref('stg_country') }}
where country_code !~ '^[A-Z0-9]{3}$'
