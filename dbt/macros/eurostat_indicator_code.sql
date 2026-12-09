{#- Indicator code for a raw.eurostat_observations row (alias o), the same in every staging model:
    tin00098       ESTAT.<indic_is>.<ind_type>.<unit>   e.g. ESTAT.I_IUSELL.IND_TOTAL.PC_IND
    isoc_bde15ag   ESTAT.<dataset>.<nace_r2>            e.g. ESTAT.ISOC_BDE15AG.ICT
    isoc_eb_ain2   ESTAT.<dataset>.<indic_is>           e.g. ESTAT.ISOC_EB_AIN2.E_AI_TANY
                   (fetch_eurostat.py fixes size_emp, nace_r2 and unit to one value each)
    lc_lci_lev     ESTAT.<dataset>.<lcstruct>           e.g. ESTAT.LC_LCI_LEV.D11
                   (fetch_eurostat.py fixes nace_r2 and unit to one value each)
    (structure_id is e.g. ESTAT:ISOC_BDE15AG(1.0)) -#}
{% macro eurostat_indicator_code(o) -%}
case
    when {{ o }}.lcstruct is not null
        then 'ESTAT.' || split_part(split_part({{ o }}.structure_id, ':', 2), '(', 1) || '.' || {{ o }}.lcstruct
    when {{ o }}.size_emp is not null
        then 'ESTAT.' || split_part(split_part({{ o }}.structure_id, ':', 2), '(', 1) || '.' || {{ o }}.indic_is
    when {{ o }}.nace_r2 is not null
        then 'ESTAT.' || split_part(split_part({{ o }}.structure_id, ':', 2), '(', 1) || '.' || {{ o }}.nace_r2
    else 'ESTAT.' || {{ o }}.indic_is || '.' || {{ o }}.ind_type || '.' || {{ o }}.unit
end
{%- endmacro %}
