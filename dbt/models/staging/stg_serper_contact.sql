-- Every contact detail the Serper results offer for a company, one row per candidate, before choosing.
--   channel    phone, email, website, facebook or instagram
--   matched    the result carrying it names the company (macro names_match on the title, or on the
--              website's domain); unmatched candidates are kept only where the search was specific
--              enough to be worth a look (the first Maps result, the knowledge panel)
--   priority   lower wins among candidates of one channel with the same `matched`
-- Emails: only generic mailboxes (info@, contact@, kontakt@, ...), never a person's address, and only
-- from a result whose title or snippet names the company.
with company as (
    select pdl_id, name_key from {{ ref('stg_pdl_company') }}
),

places as (
    select
        r.pdl_id,
        (p.value ->> 'position')::integer as position,
        p.value ->> 'title' as title,
        nullif(p.value ->> 'phoneNumber', '') as phone,
        nullif(p.value ->> 'website', '') as website,
        {{ names_match(name_key('p.value ->> \'title\''), 'c.name_key') }} as matched
    from {{ ref('stg_serper_result') }} r
    join company c using (pdl_id)
    cross join lateral jsonb_array_elements(
        case when jsonb_typeof(r.response -> 'places') = 'array' then r.response -> 'places' else '[]' end) p
    where r.endpoint = 'places'
),

knowledge as (
    select
        r.pdl_id,
        nullif(r.response -> 'knowledgeGraph' ->> 'website', '') as website,
        {{ names_match(name_key('r.response -> \'knowledgeGraph\' ->> \'title\''), 'c.name_key') }} as matched
    from {{ ref('stg_serper_result') }} r
    join company c using (pdl_id)
    where r.endpoint = 'search' and jsonb_typeof(r.response -> 'knowledgeGraph') = 'object'
),

organic as (
    select
        r.pdl_id,
        c.name_key,
        (o.value ->> 'position')::integer as position,
        o.value ->> 'link' as link,
        lower(substring(o.value ->> 'link' from '^https?://(?:www\.)?([^/:?#]+)')) as host,
        o.value ->> 'title' as title,
        o.value ->> 'snippet' as snippet
    from {{ ref('stg_serper_result') }} r
    join company c using (pdl_id)
    cross join lateral jsonb_array_elements(
        case when jsonb_typeof(r.response -> 'organic') = 'array' then r.response -> 'organic' else '[]' end) o
    where r.endpoint = 'search'
),

organic_matched as (
    select
        *,
        {{ names_match(name_key('title'), 'name_key') }} as title_matched,
        {{ names_match(name_key('split_part(host, \'.\', 1)'), 'name_key') }}
            or {{ names_match('regexp_replace(host, \'[^a-z0-9]\', \'\', \'g\')', 'name_key') }} as host_matched
    from organic
),

emails as (
    select
        pdl_id,
        position,
        lower(m[1]) as email,
        title_matched or position(name_key in regexp_replace(lower(snippet), '[^a-z0-9]', '', 'g')) > 0 as matched
    from organic_matched
    cross join lateral regexp_matches(coalesce(snippet, ''), '([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})', 'g') m
    where length(name_key) >= 4
),

candidates as (
    select pdl_id, 'phone' as channel, phone as value, matched, 10 + position as priority
    from places where phone is not null and (matched or position = 1)
    union all
    select pdl_id, 'website', website, matched, 10 + position
    from places where website is not null and (matched or position = 1)
    union all
    select pdl_id, 'website', website, matched, 30
    from knowledge where website is not null
    union all
    select pdl_id, 'website', link, true, 50 + position
    from organic_matched
    where host_matched
      and host !~ '(^|\.)(linkedin|facebook|instagram|twitter|x|youtube|tiktok|wikipedia|google)\.[a-z.]+$'
    union all
    select pdl_id, 'facebook', link, true, 50 + position
    from organic_matched where title_matched and host ~ '(^|\.)facebook\.com$'
    union all
    select pdl_id, 'instagram', link, true, 50 + position
    from organic_matched where title_matched and host ~ '(^|\.)instagram\.com$'
    union all
    select pdl_id, 'email', email, true, 70 + position
    from emails
    where matched
      and split_part(email, '@', 1) ~ '^(info|contact|kontakt|hello|hallo|hej|hei|office|mail|post|sales|support|team|admin|bonjour|ciao|biuro|kontor|enquiries|inquiries|service|booking|reservations?)$'
)

select distinct pdl_id, channel, value, matched, priority
from candidates
