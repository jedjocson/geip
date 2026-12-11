-- Every contact detail the SerpApi results offer for a company, one row per candidate, before choosing.
--   channel    phone, email, website, facebook or instagram. A "website" on Google Maps or in the knowledge
--              panel that is really a Facebook or Instagram page counts as that; a LinkedIn or other
--              social page is dropped (it is not the company's site, and Firecrawl can't scrape it)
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
        nullif(p.value ->> 'phone', '') as phone,
        {{ strip_tracking('p.value ->> \'website\'') }} as website,
        {{ names_match(name_key('p.value ->> \'title\''), 'c.name_key') }} as matched
    from {{ ref('stg_serpapi_result') }} r
    join company c using (pdl_id)
    cross join lateral jsonb_array_elements({{ serpapi_places('r.response') }}) p
    where r.endpoint = 'maps'
),

knowledge as (
    select
        r.pdl_id,
        {{ strip_tracking('r.response -> \'knowledge_graph\' ->> \'website\'') }} as website,
        {{ names_match(name_key('r.response -> \'knowledge_graph\' ->> \'title\''), 'c.name_key') }} as matched
    from {{ ref('stg_serpapi_result') }} r
    join company c using (pdl_id)
    where r.endpoint = 'search' and jsonb_typeof(r.response -> 'knowledge_graph') = 'object'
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
    from {{ ref('stg_serpapi_result') }} r
    join company c using (pdl_id)
    cross join lateral jsonb_array_elements(
        case when jsonb_typeof(r.response -> 'organic_results') = 'array' then r.response -> 'organic_results'
             else '[]' end) o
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

-- The websites Google Maps and the knowledge panel give, sorted by what they really are.
given_websites as (
    select
        pdl_id,
        website,
        matched,
        priority,
        case
            when {{ url_host('website') }} ~ '(^|\.)facebook\.com$' then 'facebook'
            when {{ url_host('website') }} ~ '(^|\.)instagram\.com$' then 'instagram'
            when {{ social_host(url_host('website')) }} then null
            else 'website'
        end as channel
    from (
        select pdl_id, website, matched, 10 + position as priority
        from places where matched or position = 1
        union all
        select pdl_id, website, matched, 30
        from knowledge
    ) w
    where website is not null
),

candidates as (
    select pdl_id, 'phone' as channel, phone as value, matched, 10 + position as priority
    from places where phone is not null and (matched or position = 1)
    union all
    select pdl_id, channel, website, matched, priority
    from given_websites where channel is not null
    union all
    select pdl_id, 'website', link, true, 50 + position
    from organic_matched
    where host_matched
      and not {{ social_host('host') }}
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
      and {{ generic_mailbox('email') }}
)

select distinct pdl_id, channel, value, matched, priority
from candidates
