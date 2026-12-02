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

## Transformations and tests (dbt)

Commands: [SETUP.md, part 6](SETUP.md#6-local-development-optional).

- `staging.*`: loaded files, every version of every value, countries and indicators (latest file wins).
  The `indicator_units` seed gives the units; otherwise the text in parentheses in the indicator name is used.
- `core.*`: `country`, `indicator`, `observation` (current value for the selected countries and years) and
  `observation_history` (previous values when a newer file revises a number).
- Selection vars (`dbt/dbt_project.yml`): `countries` (default: every country; aggregates such as World,
  regions and income groups are skipped), `start_year`, `end_year`, `years` (window size, default 10; the
  window ends at the latest year in the data). Widening or narrowing the selection is a dbt rebuild, no reload.
- Tests (`dbt/models/**/*.yml`, `dbt/tests/`): unique/not-null keys, foreign keys between observations,
  countries, indicators and files, ISO3 country-code format, year range, known units (warns), observations
  trace to loaded files, loaded files reconcile with their raw rows.

dbt runs as the last step of the `geip_refresh` DAG; a failing test fails the run.

## Dashboards (Metabase)

Metabase (http://localhost:3000) reads the `marts` schema of the `geip` database. Setup:
[SETUP.md, part 5](SETUP.md#5-dashboards-metabase).

## Scheduled refreshes (Airflow, Docker Compose)

`docker compose up -d --build` starts `geip-db`, Airflow's metadata DB, `airflow-init`, the webserver
(http://localhost:8080) and the scheduler. Setup: [SETUP.md, parts 2–4](SETUP.md#2-configure).

The `geip_refresh` DAG (`dags/geip_refresh.py`) runs Mondays 06:00 UTC: `fetch_worldbank`, `ingest_worldbank`, then `dbt_build`.
It starts paused; unpause it in the UI. Trigger it with config `{"start_year": 2000}` (dbt builds a wider window) or `{"force": true}` (reload raw files) to backfill.
The data lives in the `geip-db` container, published on `localhost:5433`:
`psql -h localhost -p 5433 -U postgres geip`. Containers restart with Docker, so make sure Docker starts at login.

## How the pipeline works

Every Monday morning the system automatically updates itself. Airflow runs one job, named `geip_refresh`, made of three steps. Each step starts only when the one before it has finished without problems.

```mermaid
flowchart LR
    A["1. Fetch<br/>Download the latest<br/>World Bank files"] --> B["2. Load<br/>Store the files in<br/>the database as-is"]
    B --> C["3. Build and check<br/>Clean the data, build the<br/>report tables, run quality checks"]
    C --> D[("Metabase<br/>dashboards")]
```

| Step | What happens | Why it matters |
|---|---|---|
| **1. Fetch** (`fetch_worldbank`) | Downloads the newest indicator files (GDP, population, inflation, unemployment) from the World Bank. | Gets us the latest published numbers. Files that haven't changed are skipped. |
| **2. Load** (`ingest_worldbank`) | Copies the downloaded files into the database, untouched. | Keeps an exact record of what the World Bank sent us, so any number can be traced back to its source file. |
| **3. Build and check** (`dbt_build`) | Cleans the raw data, builds the ready-to-chart tables that Metabase reads, and runs about 45 automatic quality checks. | If a check fails (for example, a country appears twice for the same year), the job stops and shows as failed, instead of putting wrong numbers on a dashboard. |

**What this means for dashboard users**

- Dashboards show data as of the last successful Monday run. Nothing needs to be done to refresh them.
- If the run fails, the job is flagged red in Airflow so someone can look into it. Tables built before the failure may already hold the new numbers, so a red run is a signal to check before relying on the dashboards.
- It's safe to run the job again: re-running never duplicates data.

**What to do if something looks wrong**

1. Open Airflow at http://localhost:8080 and find `geip_refresh`.
2. Green squares mean a step worked. A red square marks the step that failed. Click it, then **Logs**, to see why.
3. After fixing the problem, click the red step and choose **Clear** to retry. You can also press the play button to run the whole job on demand.
