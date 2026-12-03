select country_code, indicator_code, value
from {{ ref('observation') }}
where value < 0
    and indicator_code in (
        'NY.GDP.MKTP.CD',
        'SP.POP.TOTL'
    )
