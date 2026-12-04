# Setup guide

This guide takes you from a fresh Mac to working dashboards. Follow parts 1–5 in order. Part 6 is only for
people who want to change the pipeline code. For what the pipeline does, see
[How the pipeline works](README.md#how-the-pipeline-works) in the README.

Everything runs locally in Docker. Nothing needs a paid cloud service.

| What | Where | Used for |
|---|---|---|
| `geip-db` (PostgreSQL) | `localhost:5433` | The project's data |
| Airflow | http://localhost:8080 | Runs the weekly refresh (fetch → load → dbt) |
| Metabase | http://localhost:3000 | Dashboards |

## 1. What you need first

- **Docker Desktop** ([download](https://www.docker.com/products/docker-desktop/)). Open it once, then in
  *Settings → General* turn on **Start Docker Desktop when you sign in**. The containers only run (and the
  Monday refresh only happens) while Docker is running.
- **git**, to clone the repository. Running `git --version` in Terminal offers to install it if it's missing.
- Only for part 6: **Python 3.12** (for example `brew install python@3.12`).

Check Docker works:

```bash
docker compose version
```

## 2. Configure

Clone the repository and create your settings file from the template:

```bash
git clone <repository-url> geip
cd geip
cp .env.example .env
```

Open `.env` in an editor and replace each `<...>` value:

| Setting | What to put |
|---|---|
| `GEIP_DB_PASSWORD` | A password you choose for the project database. **Letters and digits only.** It's pasted into the connection URLs, where symbols such as `@` or `/` would break them. |
| `AIRFLOW_FERNET_KEY` | The output of `openssl rand -base64 32 \| tr '+/' '-_'` |
| `AIRFLOW_SECRET_KEY` | The output of `openssl rand -hex 32` |
| `AIRFLOW_ADMIN_PASSWORD` | A password you choose for logging in to Airflow. The username is `AIRFLOW_ADMIN_USER` (`admin`). |
| `WTO_API_KEY` | Your WTO API key. Sign up at https://apiportal.wto.org, subscribe to the Timeseries API, and copy the primary key from https://apiportal.wto.org/profile. Required: without it the refresh fails at its first step. |

Leave `DATABASE_URL` and `TEST_DATABASE_URL` as they are; they pick up `GEIP_DB_PASSWORD` automatically.

`.env` is ignored by git, so your passwords stay on your machine.

## 3. Start everything

```bash
docker compose up -d --build
```

The first run builds the Airflow image and takes a few minutes. It starts the project database, Airflow's own
database, a one-off `airflow-init` job (sets up Airflow and creates your admin user), the Airflow webserver and
the scheduler.

Check it worked:

```bash
docker compose ps
```

`geip-db`, `airflow-db`, `airflow-webserver` and `airflow-scheduler` should show as running (the webserver
may say `health: starting` for up to a minute). `airflow-init` is meant to have exited. If anything else is
missing, see [Troubleshooting](#7-troubleshooting).

All containers restart automatically whenever Docker starts, so you only need this step once.

## 4. Load the data for the first time

1. Open http://localhost:8080 and log in with `admin` and your `AIRFLOW_ADMIN_PASSWORD`.
2. Find the `geip_refresh` job. It starts **paused**: click the toggle on the left to unpause it. From now
   on it runs by itself every Monday at 06:00 UTC.
3. Don't wait for Monday: click the **▶ (Trigger DAG)** button on the right to run it now.
4. Click `geip_refresh` to watch it. After a few minutes the five steps (`fetch_wto`, `ingest_wto`,
   `fetch_eurostat`, `ingest_eurostat`, `dbt_build`) should all be green. A red step means something failed. See
   [What to do if something looks wrong](README.md#how-the-pipeline-works).

The data is now in the `geip` database. To look at it directly (asks for `GEIP_DB_PASSWORD`; needs `psql`,
for example from `brew install libpq`):

```bash
psql -h localhost -p 5433 -U postgres geip
```

## 5. Dashboards (Metabase)

Start Metabase. The volume keeps your dashboards and settings if the container is ever removed:

```bash
docker run -d --name metabase --restart unless-stopped -p 3000:3000 \
  -v metabase-data:/metabase-data -e MB_DB_FILE=/metabase-data/metabase.db \
  metabase/metabase
```

Wait a minute, then open http://localhost:3000 and create your Metabase account. When it asks you to add
data (or later under *Admin settings → Databases → Add database*), choose **PostgreSQL** and enter:

| Field | Value |
|---|---|
| Host | `host.docker.internal` |
| Port | `5433` |
| Database name | `geip` |
| Username | `postgres` |
| Password | your `GEIP_DB_PASSWORD` |

Build charts on the tables in the **`marts`** schema. They're the ready-to-chart tables the pipeline refreshes
every week.

## 6. Local development (optional)

Only needed if you want to change and run the pipeline code yourself, outside Airflow. It uses the same
`geip-db` database, so keep the containers from part 3 running.

### Install

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### Run the steps by hand

The Python scripts and the tests read `.env` themselves. dbt doesn't, so load `.env` into your terminal first (once
per terminal window):

```bash
set -a; . ./.env; set +a
```

Then:

```bash
.venv/bin/python fetch_wto.py                 # only download the latest data into datasources/wto/
.venv/bin/python ingest_wto.py --dry-run      # download and parse, don't touch the database
.venv/bin/python ingest_wto.py                # download, create raw tables if missing, load
.venv/bin/python ingest_wto.py --no-fetch     # load the file already in datasources/wto/ (offline)
.venv/bin/python ingest_wto.py --force        # reload a download that was already loaded
.venv/bin/python fetch_eurostat.py            # only download the latest data into datasources/eurostat/
.venv/bin/python ingest_eurostat.py           # same flags as ingest_wto.py (--dry-run, --no-fetch, --force)
.venv/bin/dbt build --project-dir dbt --profiles-dir dbt     # build the tables and run the quality checks
.venv/bin/dbt build --project-dir dbt --profiles-dir dbt --vars '{countries: [IRL, USA], start_year: 2005}'
```

Rerunning any of these is safe: unchanged downloads are skipped and nothing is loaded twice. See the README
for what ingest ([WTO](README.md#ingestion-wto-api), [Eurostat](README.md#ingestion-eurostat-api)) and
[dbt](README.md#transformations-and-tests-dbt) build.

### Run the tests

The database tests delete and recreate schemas, so they use a separate, throwaway `geip_test` database in the
same container. Create it once:

```bash
docker compose exec geip-db createdb -U postgres geip_test
```

Then:

```bash
.venv/bin/pytest tests
```

Without `geip_test` the database tests are skipped, not failed.

## 7. Troubleshooting

**`Cannot connect to the Docker daemon` / `docker: command not found`**
Docker Desktop isn't running (or isn't installed). Open it, wait until it says it's running, and try again.

**`port is already allocated` / `address already in use`**
Something else is using port 5433, 8080 or 3000. Find it with `lsof -i :5433` (use the port from the error) and
stop it, or stop the old container with `docker ps` and `docker stop <name>`.

**`airflow-init` exited with an error, or the webserver and scheduler never start**
Usually a `<...>` placeholder is still in `.env`, or a value is missing (the error names it, e.g.
`set AIRFLOW_FERNET_KEY in .env`). See the details with `docker compose logs airflow-init`, fix `.env`, then run
`docker compose up -d` again.

**`fetch_wto` fails with `WTO_API_KEY is not set`**
Add your key to `.env` (part 2), then run `docker compose up -d` so Airflow picks it up, and clear the failed
step. A `401` error instead means the key is wrong or not subscribed to the Timeseries API.

**`geip_refresh` never runs**
It's still paused. Unpause it with the toggle next to its name in Airflow (part 4).

**dbt or `ingest_wto.py`: `password authentication failed for user "postgres"`**
- For dbt: you haven't run `set -a; . ./.env; set +a` in this terminal window.
- If you changed `GEIP_DB_PASSWORD` after the first `docker compose up`, the database still has the old one:
  Postgres only reads the password when the database is first created. Put the old password back, or change it
  inside the database:
  `docker compose exec geip-db psql -U postgres -c "ALTER USER postgres PASSWORD '<new password>'"`,
  then `docker compose up -d` so Airflow picks up the new password from `.env`.
