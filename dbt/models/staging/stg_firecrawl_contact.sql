-- Every contact detail found on a company's own website (Firecrawl: its home page and one contact
-- page), one row per candidate, before choosing. mart_leads uses them only while `website` is still
-- the website it shows for the company.
--   channel    phone, email, facebook or instagram
--   priority   lower wins among candidates of one channel (see stg_serpapi_contact for the scale)
-- Phones: tel: links, or a number written after Tel / Phone / Telefon / Tlf / ... (8 to 15 digits).
-- Emails: mailto: links or addresses in the text, generic mailboxes only (info@, contact@, ...), never
-- a person's address. Pages that answered with an error (status 400 or more) are ignored.
with pages as (
    select
        r.pdl_id,
        r.website,
        coalesce(p.value -> 'response' -> 'data' ->> 'markdown', '') as markdown,
        case when jsonb_typeof(p.value -> 'response' -> 'data' -> 'links') = 'array'
             then p.value -> 'response' -> 'data' -> 'links' else '[]' end as links,
        p.value -> 'response' -> 'data' -> 'metadata' ->> 'statusCode' as status
    from {{ ref('stg_firecrawl_result') }} r
    cross join lateral jsonb_array_elements(
        case when jsonb_typeof(r.response -> 'pages') = 'array' then r.response -> 'pages' else '[]' end) p
),

ok as (
    select * from pages where status is null or status !~ '^\d+$' or status::integer < 400
),

links as (
    select pdl_id, website, trim(l.value #>> '{}') as link
    from ok cross join lateral jsonb_array_elements(links) l
    where jsonb_typeof(l.value) = 'string'
    union
    select pdl_id, website, m[1]
    from ok cross join lateral regexp_matches(markdown, '((?:mailto|tel):[^)\s"''<>]+)', 'gi') m
),

phones as (
    select pdl_id, website, trim(regexp_replace(replace(substring(link from 5), '%20', ' '), '[?;,].*$', '')) as phone,
        20 as priority
    from links where link ~* '^tel:'
    union all
    select pdl_id, website, trim(m[1]), 22
    from ok cross join lateral regexp_matches(markdown,
        '\m(?:tel|tél|phone|telephone|téléphone|telefon|telefono|telefone|tlf|puh|mobil|mobile)\.?\s*(?:\([^)]{0,10}\))?\s*[:.]?\s*(\+?\(?[0-9][0-9 ()./-]{6,}[0-9])',
        'gi') m
),

emails as (
    select pdl_id, website, lower(split_part(substring(link from 8), '?', 1)) as email, 40 as priority
    from links where link ~* '^mailto:'
    union all
    select pdl_id, website, lower(m[1]), 42
    from ok cross join lateral regexp_matches(markdown, '([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})', 'g') m
),

candidates as (
    select pdl_id, website, 'phone' as channel, phone as value, priority
    from phones where length(regexp_replace(phone, '\D', '', 'g')) between 8 and 15
    union all
    select pdl_id, website, 'email', email, priority
    from emails where email ~ '^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$' and {{ generic_mailbox('email') }}
    union all
    select pdl_id, website, 'facebook', link, 45
    from links
    where link ~* '^https?://([a-z0-9-]+\.)?facebook\.com/(?!sharer|share|plugins|dialog|tr\M|login|policies|privacy|help)[^/?#]+/?(\?id=\d+)?$'
    union all
    select pdl_id, website, 'instagram', link, 45
    from links
    where link ~* '^https?://(www\.)?instagram\.com/(?!p/|reel|explore|accounts)[a-z0-9_.]+/?$'
)

select distinct pdl_id, website, channel, value, priority
from candidates
