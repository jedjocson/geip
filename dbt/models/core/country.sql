{{ config(alias='country') }}
select * from {{ ref('stg_country') }}
