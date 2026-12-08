{#- Indicator code for a raw.eurostat_observations row (alias o), the same in every staging model:
    tin00098       ESTAT.<indic_is>.<ind_type>.<unit>   e.g. ESTAT.I_IUSELL.IND_TOTAL.PC_IND
    isoc_bde15ag   ESTAT.<dataset>.<nace_r2>            e.g. ESTAT.ISOC_BDE15AG.ICT
    (structure_id is e.g. ESTAT:ISOC_BDE15AG(1.0)) -#}
{% macro eurostat_indicator_code(o) -%}
case
    when {{ o }}.nace_r2 is not null
        then 'ESTAT.' || split_part(split_part({{ o }}.structure_id, ':', 2), '(', 1) || '.' || {{ o }}.nace_r2
    else 'ESTAT.' || {{ o }}.indic_is || '.' || {{ o }}.ind_type || '.' || {{ o }}.unit
end
{%- endmacro %}
