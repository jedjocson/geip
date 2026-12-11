{#- A company or result name reduced for matching: lowercase, legal forms (GmbH, Ltd, ApS, sp. z o.o., ...)
    dropped, then everything but a-z and 0-9 removed, so "777 - Bar Restaurant ApS" and "777 bar
    restaurant" both become 777barrestaurant. Accented letters are dropped on both sides alike. -#}
{% macro name_key(expr) -%}
regexp_replace(
    regexp_replace(
        regexp_replace(lower(coalesce({{ expr }}, '')), '[^a-z0-9]+', ' ', 'g'),
        '\m(gmbh|ug|ag|kg|ltd|limited|plc|llp|llc|inc|sas|sasu|sarl|sa|srl|srls|spa|ab|as|asa|aps|ivs|oy|bv|nv|sp z o o|spolka z o o|sp k|s c|ltd co|co)\M',
        ' ', 'g'),
    '[^a-z0-9]', '', 'g')
{%- endmacro %}

{#- True when two name keys name the same company: one contains the other, both 4+ characters long. -#}
{% macro names_match(a, b) -%}
(length({{ a }}) >= 4 and length({{ b }}) >= 4
 and (strpos({{ a }}, {{ b }}) > 0 or strpos({{ b }}, {{ a }}) > 0))
{%- endmacro %}

{#- The Google Maps results in a SerpApi google_maps response, as a jsonb array: `local_results`, or, when
    Google went straight to one place, `place_results` as a one-element array (position 1). -#}
{% macro serpapi_places(response) -%}
case
    when jsonb_typeof({{ response }} -> 'local_results') = 'array' then {{ response }} -> 'local_results'
    when jsonb_typeof({{ response }} -> 'place_results') = 'object'
        then jsonb_build_array(jsonb_build_object('position', 1) || ({{ response }} -> 'place_results'))
    else '[]'::jsonb
end
{%- endmacro %}
