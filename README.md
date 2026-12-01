# Global Economic Intelligence Platform

Project brief  •  Beginner-friendly  •  Zero additional infrastructure budget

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
## Running the ingestion (World Bank CSVs)

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
docker compose up -d geip-db                     # Postgres on localhost:5433 (see "Scheduled refreshes")
export DATABASE_URL=postgresql://postgres:<GEIP_DB_PASSWORD>@localhost:5433/geip

.venv/bin/python ingest.py --dry-run             # download, parse, no database
.venv/bin/python ingest.py                       # download, create tables if missing, load
.venv/bin/python ingest.py                       # rerun: unchanged downloads are skipped
.venv/bin/python ingest.py --no-fetch            # load the files already in datasources/ (offline)
.venv/bin/python fetch.py                        # only download the latest CSVs into datasources/
.venv/bin/python ingest.py --start-year 2000     # backfill a wider window
.venv/bin/python ingest.py --countries first10countries.txt   # only these countries
.venv/bin/pytest tests                           # DB tests need TEST_DATABASE_URL (a throwaway DB)
```

By default every country in the World Bank metadata is loaded (aggregates such as World, regions and income
groups are skipped). To limit it, pass a file of ISO3 codes: `--countries first10countries.txt`. Each `datasources/<folder>/` holds one World Bank download
(`API_*.csv` + its two `Metadata_*` files); the folder name doesn't matter. Each run of `ingest.py` first
re-downloads these from the World Bank (see `fetch.py`); if a download fails, the existing files are used.

Tables: `raw.files` (one row per file, sha256, source date, status), `raw.observations` (every value as parsed),
`core.country`, `core.indicator` (with unit and frequency), `core.observation` (target countries and years),
`core.observation_history` (previous values when a source revises a number).

## Dashboard (Streamlit)

```bash
.venv/bin/streamlit run dashboard.py             # http://localhost:8501, reads DATABASE_URL
```

Line charts of `core.observation` with filters for indicator, countries and years. "One indicator" shows a
single chart with its unit, frequency and source date, plus a data table and CSV download; "All indicators"
shows the four side by side. Turn on *Log scale* when countries differ by orders of magnitude (GDP,
population). Aggregates such as "World" are available but not selected by default. Data is cached for
5 minutes; *Reload data* refreshes it after an ingest.

## Transformations and tests (dbt)

`ingest.py` loads and cleans the files into `raw.*` and `core.*`. The dbt project in `dbt/` builds on `core.*`:

```bash
export DBT_HOST=localhost DBT_PORT=5433 DBT_PASSWORD=<GEIP_DB_PASSWORD>
.venv/bin/dbt build --project-dir dbt --profiles-dir dbt      # build models, then run all tests
.venv/bin/dbt test  --project-dir dbt --profiles-dir dbt      # tests only
```

- `staging.*` (views): one thin model per `core` table.
- `marts.*` (tables): `fct_observation` (labelled current values, the shape the dashboard queries),
  `fct_observation_change` (previous value, change and % change), `fct_latest_observation`, `fct_revision`.
- Tests (`dbt/models/**/*.yml`, `dbt/tests/`): unique/not-null keys, foreign keys between observations,
  countries, indicators and files, ISO3 country-code format, year range, known units (warns), observations
  trace to loaded files, loaded files reconcile with their raw rows, `fct_observation` keeps every row.

dbt runs as the last step of the `geip_refresh` DAG; a failing test fails the run.

## Scheduled refreshes (Airflow, Docker Compose)

```bash
cp .env.example .env                 # fill in the <...> values (GEIP_DB_PASSWORD, Airflow keys, admin password)
docker compose up -d --build         # geip-db, Airflow metadata DB, init, webserver, scheduler
open http://localhost:8080           # Airflow UI; log in with AIRFLOW_ADMIN_USER / AIRFLOW_ADMIN_PASSWORD
```

The `geip_refresh` DAG (`dags/geip_refresh.py`) runs Mondays 06:00 UTC: `fetch_worldbank`, `ingest_worldbank`, then `dbt_build`.
It starts paused; unpause it in the UI. Trigger it with config `{"start_year": 2000}` or `{"force": true}` to backfill.
The data lives in the `geip-db` container, published on `localhost:5433`:
`psql -h localhost -p 5433 -U postgres geip`. Containers restart with Docker, so make sure Docker starts at login.
