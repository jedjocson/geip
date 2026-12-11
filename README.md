# Global Economic Intelligence Platform

Project brief  •  Beginner-friendly  •  Zero additional infrastructure budget

> **Getting started:** see [SETUP.md](SETUP.md) to set everything up (Supabase, GitHub Actions, the Streamlit dashboard)
> and for the development commands.

## The question

The dashboard exists to answer one question for our startup:

> **Which countries should we target for client acquisition?**

It answers it with WTO data on imports of telecommunications, computer and information services (ICT
services): how much each country buys of these services from abroad, every year since 2005. A country that
already imports a lot of ICT services has buyers used to purchasing them from foreign providers. A country
whose imports are growing fast is a market that is opening up. The dashboard should make both visible:

- **Market size:** each country's latest ICT services imports, in US$ (`marts.mart_indicator_latest`).
- **Momentum:** year-over-year change and the trend over the last 10 years
  (`marts.mart_indicator_by_country_year`, `marts.mart_country_year_wide`).
- **Digital readiness:** the share of people who sell goods or services online (Eurostat), a sign of how
  comfortable a market is with buying and selling digitally (`individuals_selling_online_pct`).
- **Working-hours overlap:** how many hours a 9-5 workday in Manila (UTC+8, no daylight saving) shares with
  a 9-5 workday in each country, in European winter and summer (`marts.mart_country_timezone_overlap`). Each
  country's capital zone comes from the `country_timezones` seed; dbt vars `home_timezone`,
  `workday_start_hour` and `workday_end_hour` change the assumption.
- **Priorities:** sales weights each indicator 0-5 and the dashboard ranks countries by the weighted average
  of their ranks on each, with a breakdown of what drives each score. Weights live in the URL, so a view can
  be shared.
- **Freshness:** how many years behind each country's latest figure is (`years_behind`), so a ranking isn't
  built on stale numbers.

What the data doesn't say: imports measure cross-border purchases only, not a country's whole ICT market, and
they say nothing about competition, regulation or how easy a market is to sell into. Treat the ranking as a
shortlist to investigate, not a decision.

## Objective
Build an automated data platform that collects, standardizes and analyzes WTO trade-in-services and Eurostat
digital-economy data across
countries, to answer the question above. Focus on foundational data engineering skills and a reproducible
pipeline rather than a complex frontend.

## Public data source
- WTO Timeseries API — apiportal.wto.org (free API key required). Indicator `BAT_BV_M`, the Balanced Trade in
  Services dataset (BaTiS): services imports, balanced values, in million US$.
- Eurostat dissemination API (SDMX 3.0, no key). Dataset `tin00098`: individuals using the internet for
  selling goods or services, % of individuals. Dataset `isoc_bde15ag`: percentage of the ICT sector in gross
  value added (ICT total, ICT manufacturing, ICT services). Dataset `isoc_eb_ain2`: enterprises' use of
  artificial intelligence, % of enterprises with 10 or more persons employed. Dataset `lc_lci_lev`: hourly labour
  costs in information and communication, in euros.

## Features
- Automated ingestion: fetch from the WTO and Eurostat APIs on a schedule. Preserve raw responses and ingestion timestamps.
- Data cleaning and modeling: standardize country codes (WTO numeric codes and Eurostat geo codes to ISO3), indicator IDs, units and
  reporting periods; handle missing values and duplicates. Build country, indicator and observation tables.
- Incremental updates: schedule refreshes, support historical backfills and retain previous values when a
  source revises observations.
- Data quality: validate keys, units and date ranges; reconcile record counts, log failures and make reruns
  idempotent.
- Analytics: compare countries through a dashboard with filters for country and period, aimed at the
  client-acquisition question. Clearly show units and reporting frequencies.

## Technology stack
Python (requests) · PostgreSQL (Supabase, free plan) · dbt Core · GitHub Actions · Streamlit · pytest ·
Docker Compose (local test database only).
Constraint: public data and free tools; no paid cloud services. The database is on Supabase's free plan so an
online dashboard can read it; everything else runs locally.

## Scope
- Denmark, France, Germany, Ireland, Italy, Norway, Poland, Sweden, Switzerland and the UK.
- Indicators: ICT services imports from the world (`WTO.BAT_BV_M.SI`, all years) and from the Philippines, India
  and Viet Nam (`WTO.BAT_BV_M.SI.PHL`, `.IND`, `.VNM`: who already buys from us and from our competitors), individuals selling goods
  or services online (`ESTAT.I_IUSELL.IND_TOTAL.PC_IND`, 2014–2025), and the ICT sector's share of gross
  value added (`ESTAT.ISOC_BDE15AG.ICT`, with `.C_ICT` manufacturing and `.G-U_ICT` services, 2014 onwards), and
  enterprises using AI (`ESTAT.ISOC_EB_AIN2.E_AI_TANY`, with `.E_AI_P1ANY` AI for at least one purpose,
  `.E_AI_EC` ever considered AI and `.E_AI_ADOWN` AI developed by own employees; 2021, then 2023 onwards;
  no data for Switzerland or the UK), and hourly labour costs in information and communication
  (`ESTAT.LC_LCI_LEV.D1_D4_MD5`, with `.D11` wages and salaries, `.D12_D4_MD5` non-wage costs and
  `.D2-D4_MD5_RAT` the non-wage share in %; 2008, 2012, 2016, then yearly from 2020).
- Expand to more countries, service categories or Eurostat indicators once the pipeline is reliable: they are
  query parameters in `fetch_wto.py` and `fetch_eurostat.py`.

## Ingestion (WTO API)

Commands: [SETUP.md, part 6](SETUP.md#6-local-development-optional).

`fetch_wto.py` calls the WTO Timeseries API for indicator `BAT_BV_M` (BaTiS balanced services imports),
service category `SI` (telecommunications, computer and information services), partners World, the
Philippines, India and Viet Nam, for the countries above, all years (`max=10000`: the API otherwise stops at
500 rows). It needs `WTO_API_KEY` and saves the JSON response unchanged to
`datasources/wto/BAT_BV_M.json`; a failed download keeps the previous file.

`ingest_wto.py` loads every row and field of that JSON into `raw.wto_observations`, with one `raw.files` row
(source `wto`) per distinct download. The download has no publish date, so its sha256 is taken over the parsed
rows: a response that only differs in formatting is skipped, and revisions follow load order. Each run fetches
first unless `--no-fetch`. Everything else is built by dbt.

## Ingestion (Eurostat API)

`fetch_eurostat.py` calls the Eurostat SDMX 3.0 API, annual data for the countries above, no key needed:

- `tin00098`: indicator `I_IUSELL`, unit `PC_IND`, all individuals, 2014–2025.
- `isoc_bde15ag`: `nace_r2` `ICT` (total), `C_ICT` (manufacturing) and `G-U_ICT` (services), 2014 onwards.
- `isoc_eb_ain2`: indicators `E_AI_TANY`, `E_AI_P1ANY`, `E_AI_EC` and `E_AI_ADOWN`, unit `PC_ENT`, enterprises with
  10 or more persons employed (`size_emp` `GE10`) in all activities except agriculture, mining and finance
  (`nace_r2` `C10-S951_X_K`), 2021 onwards. Not for Switzerland or the UK: the API rejects them for this dataset.
- `lc_lci_lev`: `lcstruct` `D1_D4_MD5` (total labour cost), `D11` (wages and salaries), `D12_D4_MD5` (non-wage
  costs) and `D2-D4_MD5_RAT` (share of non-wage costs), `nace_r2` `J` (information and communication), unit `EUR`,
  2008 onwards. Eurostat files the non-wage share under `EUR` although it's a percentage; the `indicator_units`
  seed gives it the unit `% of labour costs`.

It saves each SDMX-CSV response unchanged to `datasources/eurostat/<dataset>.csv`; a failed download keeps the
previous file and doesn't stop the other datasets. The datasets are listed in `DATASETS` in `fetch_eurostat.py`.

`ingest_eurostat.py` loads every row and column of those CSVs (dimension codes, their English labels, the value
and its flags) into `raw.eurostat_observations`; dimensions a dataset doesn't have are NULL. Each distinct
download of each dataset gets one `raw.files` row (source `eurostat`), hashed and deduplicated the same way as
WTO. Same flags: `--no-fetch`, `--dry-run`, `--force`, plus `--dataset` to load just one.

## Transformations and tests (dbt)

Commands: [SETUP.md, part 6](SETUP.md#6-local-development-optional).

- `staging.*`: loaded downloads, every version of every value, countries and indicators. WTO's numeric economy
  codes are mapped to ISO3 with the `wto_country_codes` seed (from the API's `/reporters` list), only partner
  World and the partners in dbt var `wto_partners` (Philippines, India, Viet Nam) are kept, values are converted from million US$ to US$, and the indicator is named `WTO.BAT_BV_M.SI` (partner World) or `WTO.BAT_BV_M.SI.PHL` / `.IND` / `.VNM`.
  Eurostat geo codes are mapped to ISO3 with the `eurostat_country_codes` seed (`EL` = Greece, `UK` = United
  Kingdom; aggregates such as `EU27_2020` are not mapped), values are kept as published (percentages
  0–100, labour costs in euros per hour), and indicators are named as in the `eurostat_indicator_code` macro,
  e.g. `ESTAT.I_IUSELL.IND_TOTAL.PC_IND` or `ESTAT.LC_LCI_LEV.D11`. Both sources are unioned into one set of country,
  indicator and observation models. The `indicator_units` seed gives the unit.
- `core.*`: `country`, `indicator`, `observation` (current value for the selected countries and years) and
  `observation_history` (previous values when a newer download revises a number).
- `marts.*`: the ready-to-chart tables the dashboard reads (see [The question](#the-question)).
- Selection vars (`dbt/dbt_project.yml`): `countries` (default: every country in the data), `start_year`,
  `end_year`, `years` (window size, default 10; the window ends at the latest year in the data). Widening or
  narrowing the selection is a dbt rebuild, no reload.
- Tests (`dbt/models/**/*.yml`, `dbt/tests/`): unique/not-null keys, foreign keys between observations,
  countries, indicators and files, ISO3 country-code format, year range, known units (warns), observations
  trace to loaded downloads, loaded downloads reconcile with their raw rows, values between 0 and US$1
  trillion, every WTO economy maps to ISO3, WTO units are million US$, every Eurostat geo maps to ISO3,
  Eurostat percentages are between 0 and 100,
  Eurostat hourly labour costs are between 0 and 200 euros.

dbt runs as the last job of the weekly refresh workflow; a failing test fails the run.

## Dashboard (Streamlit)

`dashboard/app.py` answers the question above on one page: a shortlist table (market size, growth, digital
readiness, English speakers, freshness), market size against momentum, ranked bars, and trends with one
country highlighted. Filters for countries and period sit above the charts; units and frequencies are in the
captions. It reads `marts.*` in Supabase as `dashboard_reader`, a login that can only `SELECT` from `marts`
(`migrations/003_dashboard_reader.sql`), and is published, privately, on Streamlit Community Cloud. A second
page, `dashboard/pages/leads.py`, lists the leads (see [Leads](#leads-people-data-labs-linkedin-serpapi-firecrawl)),
sorted by their country's rank under the main page's priorities. Setup:
[SETUP.md, part 5](SETUP.md#5-dashboard-streamlit).

## Leads (People Data Labs, LinkedIn, SerpApi, Firecrawl)

Once the dashboard says which countries to target, the **Leads** page says which companies there we can
contact. Run by hand or with the **Leads** GitHub Actions workflow, which only runs when started, never in the
weekly refresh ([SETUP.md, Leads](SETUP.md#leads-by-hand-optional)):

1. `fetch_pdl.py` runs `pdl_companies.sql` against People Data Labs' free company dataset in Snowflake: up to 10
   small (1–50 people), recently founded companies per country with a LinkedIn page and no website in PDL. It
   saves them to `datasources/pdl/companies.csv`.
2. `fetch_serpapi.py` searches Google through SerpApi (the `google` and `google_maps` engines, in the company's
   country and language, from the `pdl_countries` seed) for every company, and saves each response as is to
   `datasources/serpapi/<pdl_id>/`.
3. `ingest_leads.py` loads both into `raw.pdl_companies` and `raw.serpapi_results`, one `raw.files` row per
   file version; the newest saved version of each file counts.
4. dbt builds `core.company` and `marts.mart_leads`: one row per company with its LinkedIn link (from PDL), the
   best phone number, generic email, website and Facebook/Instagram page found, `contactable` (at least one of
   them; LinkedIn alone doesn't count) and `match_confidence` (`high`: every detail comes from a result naming
   the company; `low`: check it first; `none`: nothing found).
5. `fetch_firecrawl.py` scrapes each website found in step 4 through Firecrawl: the home page and one contact
   page linked from it (contact, kontakt, impressum, ...), saved to `datasources/firecrawl/<pdl_id>.json`. Then
   `ingest_leads.py` (into `raw.firecrawl_results`) and dbt again: phone numbers (`tel:` links, numbers after
   "Tel", "Telefon", ...), generic mailboxes and Facebook/Instagram links from the site join the candidates,
   counting as naming the company when the website does, and `website_status` shows whether the site is up.

Only business contact points are kept: generic mailboxes such as info@ or kontakt@, company phone numbers and
pages, never people's names or personal addresses. The lead files are gitignored (the repository is public),
and the dashboard is private.

## Scheduled refreshes (GitHub Actions)

`.github/workflows/refresh.yml` runs Mondays 06:00 UTC: `load (wto)` (`fetch_wto.py` → `ingest_wto.py`) and
`load (eurostat)` (`fetch_eurostat.py` → `ingest_eurostat.py`) in parallel, then `dbt-build` once both
succeeded. One run at a time. Run it by hand from the **Actions** tab (*Run workflow*) or with
`gh workflow run refresh.yml`; the `start_year` input (e.g. `2005`, dbt builds a wider window) and the `force`
checkbox (reload raw downloads) backfill. It reads the WTO key and the Supabase login from repository secrets.
If the run added or revised values in `marts.mart_country_year_wide`, `notify_slack.py` posts a summary to Slack (optional; [SETUP.md, part 3](SETUP.md#slack-notifications-optional)).
Setup: [SETUP.md, parts 2–4](SETUP.md#2-configure).

The data lives in Supabase (`SUPABASE_DB_*` in `.env`); every job connects through its session pooler with
SSL. To query it from your machine: `psql "$DATABASE_URL"` after `set -a; . ./.env; set +a`.

## How the pipeline works

Every Monday morning the system automatically updates itself. GitHub Actions runs one workflow, named *Weekly refresh*, made of three steps, run for each source (WTO and Eurostat) side by side. Each step starts only when the one before it has finished without problems; the build waits for both sources.

```mermaid
flowchart LR
    A["1. Fetch<br/>Download the latest<br/>WTO and Eurostat data"] --> B["2. Load<br/>Store the download in<br/>the database as-is"]
    B --> C["3. Build and check<br/>Clean the data, build the<br/>report tables, run quality checks"]
    C --> D[("Streamlit<br/>dashboard")]
```

| Step | What happens | Why it matters |
|---|---|---|
| **1. Fetch** (`fetch_wto`, `fetch_eurostat`) | Downloads the newest ICT services imports figures from the WTO, and online-selling, ICT-sector-share, AI-adoption and labour-cost figures from Eurostat. | Gets us the latest published numbers. |
| **2. Load** (`ingest_wto`, `ingest_eurostat`) | Copies each download into the database, untouched. Downloads whose data hasn't changed are skipped. | Keeps an exact record of what each source sent us, so any number can be traced back to its source download. |
| **3. Build and check** (`dbt-build`) | Cleans the raw data, builds the ready-to-chart tables that the dashboard reads, and runs about 45 automatic quality checks. | If a check fails (for example, a country appears twice for the same year), the job stops and shows as failed, instead of putting wrong numbers on a dashboard. |

**What this means for dashboard users**

- Dashboards show data as of the last successful Monday run. Nothing needs to be done to refresh them.
- The WTO has no fixed release schedule for this dataset and Eurostat updates its datasets about once a year, so most weeks nothing changes.
- If the run fails, it shows with a red cross in the repository's **Actions** tab, and GitHub emails the person who last changed the workflow, so someone can look into it. Tables built before the failure may already hold the new numbers, so a red run is a signal to check before relying on the dashboards.
- It's safe to run the job again: re-running never duplicates data.

**What to do if something looks wrong**

1. Open the repository's **Actions** tab and click the latest *Weekly refresh* run.
2. A green tick means a job worked. A red cross marks the job that failed. Click it to see its log and the step
   that failed.
3. After fixing the problem, click **Re-run failed jobs**. You can also click **Run workflow** to run the whole
   refresh on demand.
