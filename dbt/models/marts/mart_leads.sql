-- One row per PDL company: its LinkedIn link and check, and the business contact details found for it.
-- Per channel the best candidate from stg_serper_contact wins: one that names the company first, then
-- the lowest priority. The website listed on LinkedIn (checked by hand) beats any search result.
--   match_confidence  high   every contact detail shown comes from a result that names the company
--                     low    at least one doesn't: check it before using it
--                     none   nothing found (or not searched yet)
--   contactable       at least one of phone, email, website, facebook, instagram. LinkedIn alone is not enough.
with candidates as (
    select pdl_id, channel, value, matched, priority from {{ ref('stg_serper_contact') }}
    union all
    select pdl_id, 'website', website_on_linkedin, true, 0
    from {{ ref('company') }} where website_on_linkedin is not null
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
        case when p.value ->> 'cid' ~ '^\d+$' then 'https://maps.google.com/?cid=' || (p.value ->> 'cid') end as maps_url,
        {{ names_match(name_key('p.value ->> \'title\''), name_key('c.company_name')) }} as matched,
        (p.value ->> 'position')::integer as position
    from {{ ref('stg_serper_result') }} r
    join {{ ref('company') }} c using (pdl_id)
    cross join lateral jsonb_array_elements(
        case when jsonb_typeof(r.response -> 'places') = 'array' then r.response -> 'places' else '[]' end) p
    where r.endpoint = 'places'
      and ({{ names_match(name_key('p.value ->> \'title\''), name_key('c.company_name')) }}
           or ((p.value ->> 'position')::integer = 1
               and coalesce(p.value ->> 'phoneNumber', p.value ->> 'website', '') <> ''))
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
    coalesce(c.linkedin_page, 'not checked') as linkedin_status,
    c.last_activity as linkedin_last_activity,
    c.employees_on_linkedin,
    c.linkedin_notes,
    c.linkedin_checked_at,
    c.searched_at,
    x.found_website,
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
