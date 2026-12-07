# Global Economic Intelligence Platform

Project brief  •  Beginner-friendly  •  Zero additional infrastructure budget

> **Getting started:** see [SETUP.md](SETUP.md) to install and run everything locally (Docker, Airflow, Supabase, the Streamlit dashboard)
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
  selling goods or services, % of individuals.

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
Python (requests) · PostgreSQL (Supabase, free plan) · dbt Core · Apache Airflow · Streamlit · pytest ·
Docker Compose.
Constraint: public data and free tools; no paid cloud services. The database is on Supabase's free plan so an
online dashboard can read it; everything else runs locally.

## Scope
- Denmark, France, Germany, Ireland, Italy, Norway, Poland, Sweden, Switzerland and the UK.
- Two indicators: ICT services imports from the world (`WTO.BAT_BV_M.SI`, all years), and individuals
  selling goods or services online (`ESTAT.I_IUSELL.IND_TOTAL.PC_IND`, 2014–2025).
- Expand to more countries, service categories or Eurostat indicators once the pipeline is reliable: they are
  query parameters in `fetch_wto.py` and `fetch_eurostat.py`.

## Ingestion (WTO API)

Commands: [SETUP.md, part 6](SETUP.md#6-local-development-optional).

`fetch_wto.py` calls the WTO Timeseries API for indicator `BAT_BV_M` (BaTiS balanced services imports),
service category `SI` (telecommunications, computer and information services), partner World, for the
countries above, all years. It needs `WTO_API_KEY` and saves the JSON response unchanged to
`datasources/wto/BAT_BV_M.json`; a failed download keeps the previous file.

`ingest_wto.py` loads every row and field of that JSON into `raw.wto_observations`, with one `raw.files` row
(source `wto`) per distinct download. The download has no publish date, so its sha256 is taken over the parsed
rows: a response that only differs in formatting is skipped, and revisions follow load order. Each run fetches
first unless `--no-fetch`. Everything else is built by dbt.

## Ingestion (Eurostat API)

`fetch_eurostat.py` calls the Eurostat SDMX 3.0 API for dataset `tin00098` (indicator `I_IUSELL`, unit
`PC_IND`, all individuals, annual) for the countries above, 2014–2025. No key is needed. It saves the SDMX-CSV
response unchanged to `datasources/eurostat/tin00098.csv`; a failed download keeps the previous file.

`ingest_eurostat.py` loads every row and column of that CSV (dimension codes, their English labels, the value
and its flags) into `raw.eurostat_observations`, with one `raw.files` row (source `eurostat`) per distinct
download, hashed and deduplicated the same way as WTO. Same flags: `--no-fetch`, `--dry-run`, `--force`.

## Transformations and tests (dbt)

Commands: [SETUP.md, part 6](SETUP.md#6-local-development-optional).

- `staging.*`: loaded downloads, every version of every value, countries and indicators. WTO's numeric economy
  codes are mapped to ISO3 with the `wto_country_codes` seed (from the API's `/reporters` list), only partner
  World is kept, values are converted from million US$ to US$, and the indicator is named `WTO.BAT_BV_M.SI`.
  Eurostat geo codes are mapped to ISO3 with the `eurostat_country_codes` seed (`EL` = Greece, `UK` = United
  Kingdom; aggregates such as `EU27_2020` are not mapped), values are kept as published (0–100), and the
  indicator is named `ESTAT.<indic_is>.<ind_type>.<unit>`. Both sources are unioned into one set of country,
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
  Eurostat percentages are between 0 and 100.

dbt runs as the last step of the `geip_refresh` DAG; a failing test fails the run.

## Dashboard (Streamlit)

`dashboard/app.py` answers the question above on one page: a shortlist table (market size, growth, digital
readiness, English speakers, freshness), market size against momentum, ranked bars, and trends with one
country highlighted. Filters for countries and period sit above the charts; units and frequencies are in the
captions. It reads `marts.*` in Supabase as `dashboard_reader`, a login that can only `SELECT` from `marts`
(`migrations/003_dashboard_reader.sql`), and is published on Streamlit Community Cloud. Setup:
[SETUP.md, part 5](SETUP.md#5-dashboard-streamlit).

## Scheduled refreshes (Airflow, Docker Compose)

`docker compose up -d --build` starts `geip-db` (the local test database), Airflow's metadata DB, `airflow-init`, the webserver
(http://localhost:8080) and the scheduler. Setup: [SETUP.md, parts 2–4](SETUP.md#2-configure).

The `geip_refresh` DAG (`dags/geip_refresh.py`) runs Mondays 06:00 UTC: `fetch_wto` → `ingest_wto` and `fetch_eurostat` → `ingest_eurostat` in parallel, then `dbt_build`.
It starts paused; unpause it in the UI. Trigger it with config `{"start_year": 2005}` (dbt builds a wider window) or `{"force": true}` (reload raw downloads) to backfill.
The data lives in Supabase (`SUPABASE_DB_*` in `.env`); every task connects through its session pooler with
SSL: `psql "$DATABASE_URL"` after `set -a; . ./.env; set +a`. Containers restart with Docker, so make sure
Docker starts at login.

## How the pipeline works

Every Monday morning the system automatically updates itself. Airflow runs one job, named `geip_refresh`, made of three steps, run for each source (WTO and Eurostat) side by side. Each step starts only when the one before it has finished without problems; the build waits for both sources.

```mermaid
flowchart LR
    A["1. Fetch<br/>Download the latest<br/>WTO and Eurostat data"] --> B["2. Load<br/>Store the download in<br/>the database as-is"]
    B --> C["3. Build and check<br/>Clean the data, build the<br/>report tables, run quality checks"]
    C --> D[("Streamlit<br/>dashboard")]
```

| Step | What happens | Why it matters |
|---|---|---|
| **1. Fetch** (`fetch_wto`, `fetch_eurostat`) | Downloads the newest ICT services imports figures from the WTO and online-selling figures from Eurostat. | Gets us the latest published numbers. |
| **2. Load** (`ingest_wto`, `ingest_eurostat`) | Copies each download into the database, untouched. Downloads whose data hasn't changed are skipped. | Keeps an exact record of what each source sent us, so any number can be traced back to its source download. |
| **3. Build and check** (`dbt_build`) | Cleans the raw data, builds the ready-to-chart tables that the dashboard reads, and runs about 45 automatic quality checks. | If a check fails (for example, a country appears twice for the same year), the job stops and shows as failed, instead of putting wrong numbers on a dashboard. |

**What this means for dashboard users**

- Dashboards show data as of the last successful Monday run. Nothing needs to be done to refresh them.
- The WTO has no fixed release schedule for this dataset and Eurostat updates `tin00098` about once a year, so most weeks nothing changes.
- If the run fails, the job is flagged red in Airflow so someone can look into it. Tables built before the failure may already hold the new numbers, so a red run is a signal to check before relying on the dashboards.
- It's safe to run the job again: re-running never duplicates data.

**What to do if something looks wrong**

1. Open Airflow at http://localhost:8080 and find `geip_refresh`.
2. Green squares mean a step worked. A red square marks the step that failed. Click it, then **Logs**, to see why.
3. After fixing the problem, click the red step and choose **Clear** to retry. You can also press the play button to run the whole job on demand.
