# Global Economic Intelligence Platform

Project brief  •  Beginner-friendly  •  Zero additional infrastructure budget

> **Getting started:** see [SETUP.md](SETUP.md) to install and run everything locally (Docker, Airflow, Metabase)
> and for the development commands.

## Objective
Build an automated data platform that collects, standardizes and analyzes economic indicators across countries. Focus on foundational data engineering skills and a reproducible pipeline rather than a complex frontend.

## Public data sources
- World Bank Open Data / API — data.worldbank.org (GDP, inflation, unemployment and population).
- FRED — fred.stlouisfed.org (additional economic series; free API key may be required).
- IMF Data — data.imf.org (optional additional source).

## Features to implement
- Automated ingestion: fetch historical data from the World Bank first, then integrate FRED. Preserve raw responses and ingestion timestamps.
- Data cleaning and modeling: standardize country codes, indicator IDs, units and reporting periods; handle missing values and duplicates. Build country, indicator and observation tables.
- Incremental updates: schedule refreshes, support historical backfills and retain previous values when sources revise observations.
- Data quality: validate keys, units and date ranges; reconcile record counts, log failures and make reruns idempotent.
- Analytics: compare countries and economic trends through a dashboard with filters for country, indicator and period. Clearly distinguish units and reporting frequencies.

## Suggested technology stack
Python (requests, Pandas) · PostgreSQL · dbt Core · Apache Airflow · Metabase OSS · pytest · Docker Compose or Podman. Start with Python and PostgreSQL before introducing orchestration and transformation tools.

## Expected deliverables
- Working ingestion and transformation pipelines, SQL data models and automated quality tests.
- Dashboard covering GDP, inflation, unemployment and population; README with local setup, architecture and pipeline execution instructions.
- Initial scope: 10 countries, four indicators and 10 years of available data; expand after the pipeline is reliable. Optional: IMF integration and anomaly detection.
Constraint: use public data and free, locally runnable tools; no paid cloud services required.

## Ingestion (World Bank CSVs)

Commands: [SETUP.md, part 6](SETUP.md#6-local-development-optional).

`ingest.py` only loads the raw schema, as the files give it: `raw.files` (one row per file, sha256, source date,
status), `raw.observations` (every value as parsed, one row per country/indicator/year per file),
`raw.country_meta` and `raw.indicator_meta`. Each `datasources/<folder>/` holds one World Bank download
(`API_*.csv` + its two `Metadata_*` files); the folder name doesn't matter. Each run first re-downloads these
(see `fetch.py`); if a download fails, the existing files are used. Everything else is built by dbt.

## Ingestion (FRED)

Commands: [SETUP.md, part 6](SETUP.md#6-local-development-optional).

FRED adds what the World Bank files don't have: **monthly** data. For the 10 countries (USA, CAN, MEX, GBR,
DEU, FRA, ITA, JPN, KOR, AUS) it loads three OECD series via FRED: the unemployment rate (`LRHUTTTT`), the
short-term interest rate (`IRSTCI01`) and the 10-year government bond yield (`IRLTLT01`). FRED's annual
cross-country series are mostly World Bank data again, so they are not loaded.

- `dbt/seeds/fred_series.csv` is the series list: `series_id, country_code, indicator_code`. `fetch_fred.py`
  downloads exactly these, and dbt uses the same file to map each series to a country and indicator. To add a
  country or series, add a row (and, for a new indicator, a row in `fred_indicators.csv` and `indicator_units.csv`).
- `fetch_fred.py` saves each series' two API responses, unchanged, as `datasources/fred/<series_id>.json`. A
  file is only rewritten when the data changed, so unchanged series are skipped on load. Needs `FRED_API_KEY`.
- `ingest_fred.py` loads them into `raw.files` (source `fred`), `raw.fred_series` and `raw.fred_observations`.
  Revisions work as for the World Bank: a changed download is a new file, and dbt keeps the old values.

## Transformations and tests (dbt)

Commands: [SETUP.md, part 6](SETUP.md#6-local-development-optional).

- `staging.*`: loaded files, every version of every value (World Bank and FRED together), countries and
  indicators (latest file wins). The `indicator_units` seed gives the units; otherwise the text in parentheses
  in the World Bank indicator name, or FRED's own units, is used.
- `core.*`: `country`, `indicator`, `observation` (current value for the selected countries and periods) and
  `observation_history` (previous values when a newer file revises a number). An observation is keyed by
  country, indicator and `period_date`, the first day of the period: `2025-01-01` is the year 2025 for an
  annual indicator and January 2025 for a monthly one. `frequency` (annual / monthly) says which.
- `marts.*`: `mart_indicator_by_period` (every frequency, with `period_label` such as `2025` or `2025-09`,
  change from the previous period and from a year earlier), `mart_indicator_by_country_year` (annual
  indicators only), `mart_country_year_wide` and `mart_indicator_latest` (each series at its latest period).
- Selection vars (`dbt/dbt_project.yml`): `countries` (default: every country; aggregates such as World,
  regions and income groups are skipped), `start_year`, `end_year`, `years` (window size, default 10; the
  window ends at the latest year in the data for each frequency, so monthly data from this year doesn't push
  the annual window past the World Bank's latest year). Widening or narrowing the selection is a dbt rebuild, no reload.
- Tests (`dbt/models/**/*.yml`, `dbt/tests/`): unique/not-null keys, foreign keys between observations,
  countries, indicators and files, ISO3 country-code format, year range, known units (warns), observations
  trace to loaded files, loaded files reconcile with their raw rows, every loaded FRED series is mapped and
  its series agree on units and frequency, and a cross-source check (warns) that FRED's monthly unemployment,
  averaged per year, is within 1 point of the World Bank's annual rate.

dbt runs as the last step of the `geip_refresh` DAG; a failing test fails the run.

## Dashboards (Metabase)

Metabase (http://localhost:3000) reads the `marts` schema of the `geip` database. Setup:
[SETUP.md, part 5](SETUP.md#5-dashboards-metabase).

## Scheduled refreshes (Airflow, Docker Compose)

`docker compose up -d --build` starts `geip-db`, Airflow's metadata DB, `airflow-init`, the webserver
(http://localhost:8080) and the scheduler. Setup: [SETUP.md, parts 2–4](SETUP.md#2-configure).

The `geip_refresh` DAG (`dags/geip_refresh.py`) runs Mondays 06:00 UTC: `fetch_worldbank` → `ingest_worldbank` and
`fetch_fred` → `ingest_fred` side by side, then `dbt_build` once both have finished.
It starts paused; unpause it in the UI. Trigger it with config `{"start_year": 2000}` (dbt builds a wider window) or `{"force": true}` (reload raw files) to backfill.
The data lives in the `geip-db` container, published on `localhost:5433`:
`psql -h localhost -p 5433 -U postgres geip`. Containers restart with Docker, so make sure Docker starts at login.

## How the pipeline works

Every Monday morning the system automatically updates itself. Airflow runs one job, named `geip_refresh`. It fetches and loads two sources side by side, the World Bank (yearly numbers) and FRED (monthly numbers), and then builds and checks the report tables. Each step starts only when the steps before it have finished without problems.

```mermaid
flowchart LR
    A["1. Fetch<br/>Download the latest<br/>World Bank files"] --> B["2. Load<br/>Store the files in<br/>the database as-is"]
    A2["1. Fetch<br/>Download the latest<br/>FRED series"] --> B2["2. Load<br/>Store the series in<br/>the database as-is"]
    B --> C["3. Build and check<br/>Clean the data, build the<br/>report tables, run quality checks"]
    B2 --> C
    C --> D[("Metabase<br/>dashboards")]
```

| Step | What happens | Why it matters |
|---|---|---|
| **1. Fetch** (`fetch_worldbank`, `fetch_fred`) | Downloads the newest yearly indicator files (GDP, population, inflation, unemployment) from the World Bank, and the monthly unemployment and interest rates for 10 countries from FRED. | Gets us the latest published numbers. Files that haven't changed are skipped. |
| **2. Load** (`ingest_worldbank`, `ingest_fred`) | Copies the downloaded files into the database, untouched. | Keeps an exact record of what each source sent us, so any number can be traced back to its source file. |
| **3. Build and check** (`dbt_build`) | Cleans the raw data, builds the ready-to-chart tables that Metabase reads, and runs about 80 automatic quality checks. | If a check fails (for example, a country appears twice for the same year), the job stops and shows as failed, instead of putting wrong numbers on a dashboard. |

**What this means for dashboard users**

- Dashboards show data as of the last successful Monday run. Nothing needs to be done to refresh them.
- If the run fails, the job is flagged red in Airflow so someone can look into it. Tables built before the failure may already hold the new numbers, so a red run is a signal to check before relying on the dashboards.
- It's safe to run the job again: re-running never duplicates data.

**What to do if something looks wrong**

1. Open Airflow at http://localhost:8080 and find `geip_refresh`.
2. Green squares mean a step worked. A red square marks the step that failed. Click it, then **Logs**, to see why.
3. After fixing the problem, click the red step and choose **Clear** to retry. You can also press the play button to run the whole job on demand.
