-- One row per PDL company: its LinkedIn link, and the business contact details found for it on Google
-- (SerpApi) and on its own website (Firecrawl).
-- Per channel the best candidate wins: one that names the company first, then the lowest priority.
-- Details from the website count as naming the company when the website does, and are used only while
-- it is still the website shown (a newer search may have found another one).
--   match_confidence  high   every contact detail shown comes from a result that names the company
--                     low    at least one doesn't: check it before using it
--                     none   nothing found (or not searched yet)
--   contactable       at least one of phone, email, website, facebook, instagram. LinkedIn alone is not enough.
with serpapi as (
    select pdl_id, channel, value, matched, priority from {{ ref('stg_serpapi_contact') }}
),

website as (
    select distinct on (pdl_id) pdl_id, value as website, matched
    from serpapi
    where channel = 'website'
    order by pdl_id, matched desc, priority, value
),

scraped as (
    select
        f.pdl_id,
        case
            when f.home_error = 'SCRAPE_DNS_RESOLUTION_ERROR' then 'no such domain'
            when f.home_status between 200 and 399 then 'up'
            when f.home_status is not null then 'HTTP ' || f.home_status
            else f.home_error
        end as website_status,
        f.scraped_at
    from {{ ref('stg_firecrawl_result') }} f
    join website w on w.pdl_id = f.pdl_id and f.website = w.website
),

candidates as (
    select pdl_id, channel, value, matched, priority from serpapi
    union all
    select f.pdl_id, f.channel, f.value, w.matched, f.priority
    from {{ ref('stg_firecrawl_contact') }} f
    join website w on w.pdl_id = f.pdl_id and f.website = w.website
),

best as (
    select distinct on (pdl_id, channel) pdl_id, channel, value, matched
    from candidates
    order by pdl_id, channel, matched desc, priority, value
),

contacts as (
    select
        pdl_id,
        max(value) filter (where channel = 'phone') as phone,
        max(value) filter (where channel = 'email') as generic_email,
        max(value) filter (where channel = 'website') as found_website,
        max(value) filter (where channel = 'facebook') as facebook_url,
        max(value) filter (where channel = 'instagram') as instagram_url,
        bool_and(matched) as all_matched,
        array_to_string(array_agg(channel order by array_position(
            array['phone', 'email', 'website', 'facebook', 'instagram'], channel)), ', ') as contact_channels
    from best
    group by pdl_id
),

-- Address and Maps link from the Maps result the phone number is taken from: the first result that
-- names the company, else the first result if it has a phone number or website (it then counts as low).
place as (
    select distinct on (r.pdl_id)
        r.pdl_id,
        nullif(p.value ->> 'address', '') as address,
        case when p.value ->> 'data_cid' ~ '^\d+$' then 'https://maps.google.com/?cid=' || (p.value ->> 'data_cid') end
            as maps_url,
        {{ names_match(name_key('p.value ->> \'title\''), name_key('c.company_name')) }} as matched,
        (p.value ->> 'position')::integer as position
    from {{ ref('stg_serpapi_result') }} r
    join {{ ref('company') }} c using (pdl_id)
    cross join lateral jsonb_array_elements({{ serpapi_places('r.response') }}) p
    where r.endpoint = 'maps'
      and ({{ names_match(name_key('p.value ->> \'title\''), name_key('c.company_name')) }}
           or ((p.value ->> 'position')::integer = 1
               and coalesce(p.value ->> 'phone', p.value ->> 'website', '') <> ''))
    order by r.pdl_id, matched desc, position
)

select
    c.pdl_id,
    c.company_name,
    c.country_code,
    coalesce(k.country_name, initcap(c.pdl_country)) as country_name,
    c.industry,
    c.size,
    c.founded,
    c.linkedin_url,
    c.searched_at,
    x.found_website,
    s.website_status,
    s.scraped_at as website_scraped_at,
    x.phone,
    x.generic_email,
    x.facebook_url,
    x.instagram_url,
    p.address,
    p.maps_url,
    coalesce(x.contact_channels, '') as contact_channels,
    x.pdl_id is not null as contactable,
    case
        when x.pdl_id is null then 'none'
        when x.all_matched and (p.pdl_id is null or p.matched) then 'high'
        else 'low'
    end as match_confidence
from {{ ref('company') }} c
left join {{ ref('country') }} k using (country_code)
left join contacts x using (pdl_id)
left join place p using (pdl_id)
left join scraped s using (pdl_id)
