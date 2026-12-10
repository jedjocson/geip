-- One row per country / year, one column per indicator. New indicators need a column here.
with pivoted as (
    select
        country_code,
        year,
        max(value) filter (where indicator_code = 'WTO.BAT_BV_M.SI') as ict_services_imports_usd,
        max(value) filter (where indicator_code = 'WTO.BAT_BV_M.SI.PHL') as ict_imports_from_phl_usd,
        max(value) filter (where indicator_code = 'WTO.BAT_BV_M.SI.IND') as ict_imports_from_ind_usd,
        max(value) filter (where indicator_code = 'WTO.BAT_BV_M.SI.VNM') as ict_imports_from_vnm_usd,
        max(value) filter (where indicator_code = 'ESTAT.I_IUSELL.IND_TOTAL.PC_IND') as individuals_selling_online_pct,
        max(value) filter (where indicator_code = 'ESTAT.ISOC_BDE15AG.ICT') as ict_sector_gva_pct,
        max(value) filter (where indicator_code = 'ESTAT.ISOC_EB_AIN2.E_AI_TANY') as enterprises_using_ai_pct,
        max(value) filter (where indicator_code = 'ESTAT.LC_LCI_LEV.D1_D4_MD5') as ict_labour_cost_eur_per_hour,
        max(value) filter (where indicator_code = 'EB.ENGLISH.TOTAL.PC_RESP') as english_speakers_pct
    from {{ ref('observation') }}
    group by country_code, year
)

select
    p.country_code,
    c.country_name,
    p.year,
    p.ict_services_imports_usd,
    p.ict_imports_from_phl_usd,
    p.ict_imports_from_ind_usd,
    p.ict_imports_from_vnm_usd,
    p.individuals_selling_online_pct,
    p.ict_sector_gva_pct,
    p.enterprises_using_ai_pct,
    p.ict_labour_cost_eur_per_hour,
    p.english_speakers_pct
from pivoted p
join {{ ref('country') }} c using (country_code)
