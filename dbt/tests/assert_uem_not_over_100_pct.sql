select country_code, indicator_code, value
from {{ ref('observation') }}
where value > 100
    and indicator_code = 'SL.UEM.TOTL.ZS'
