# Setup guide

This guide takes you from a fresh Mac to working dashboards. Follow parts 1–5 in order. Part 6 is only for
people who want to change the pipeline code. For what the pipeline does, see
[How the pipeline works](README.md#how-the-pipeline-works) in the README.

The project data lives in a free Supabase Postgres database, so the online dashboard can read it. Airflow
runs locally in Docker. Nothing needs a paid service.

| What | Where | Used for |
|---|---|---|
| Supabase (PostgreSQL) | `<region>.pooler.supabase.com` | The project's data |
| Airflow | http://localhost:8080 | Runs the weekly refresh (fetch → load → dbt) |
| `geip-db` (PostgreSQL) | `localhost:5433` | Only the throwaway `geip_test` database for the tests (part 6) |
| Streamlit dashboard | http://localhost:8501, then Streamlit Community Cloud | The dashboard (part 5) |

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

### Create the Supabase database

1. Sign up at https://supabase.com (the free plan is enough) and create a project. When it asks for a
   database password, use **letters and digits only** (the *Generate a password* button can add symbols;
   regenerate until it doesn't). Save the password: you'll need it below. Pick the region closest to you.
2. Once the project is ready, click **Connect** at the top of the dashboard and choose **Session pooler**.
   (Not *Direct connection*: it only works over IPv6, which Docker and many networks don't have.)
   It shows a URL like
   `postgresql://postgres.abcdefghijkl:[YOUR-PASSWORD]@aws-0-eu-central-1.pooler.supabase.com:5432/postgres`.

The free plan pauses a project after a week without activity. The weekly refresh (part 4) keeps it awake;
if it ever pauses, click **Restore** in the Supabase dashboard.

### Fill in `.env`

Open `.env` in an editor and replace each `<...>` value:

| Setting | What to put |
|---|---|
| `SUPABASE_DB_HOST` | The host from the Session pooler URL, e.g. `aws-0-eu-central-1.pooler.supabase.com` |
| `SUPABASE_DB_USER` | The user from that URL, `postgres.` followed by your project ref, e.g. `postgres.abcdefghijkl` |
| `SUPABASE_DB_PASSWORD` | The database password from step 1 |
| `GEIP_DB_PASSWORD` | A password you choose for the local test database. **Letters and digits only.** It's pasted into a connection URL, where symbols such as `@` or `/` would break it. |
| `AIRFLOW_FERNET_KEY` | The output of `openssl rand -base64 32 \| tr '+/' '-_'` |
| `AIRFLOW_SECRET_KEY` | The output of `openssl rand -hex 32` |
| `AIRFLOW_ADMIN_PASSWORD` | A password you choose for logging in to Airflow. The username is `AIRFLOW_ADMIN_USER` (`admin`). |
| `WTO_API_KEY` | Your WTO API key. Sign up at https://apiportal.wto.org, subscribe to the Timeseries API, and copy the primary key from https://apiportal.wto.org/profile. Required: without it the refresh fails at its first step. |

Leave the other settings (`SUPABASE_DB_PORT`, `SUPABASE_DB_NAME`, `DATABASE_URL`, `TEST_DATABASE_URL`) as
they are; the URLs are built from the values above.

`.env` is ignored by git, so your passwords stay on your machine.

## 3. Start everything

```bash
docker compose up -d --build
```

The first run builds the Airflow image and takes a few minutes. It starts the local test database, Airflow's
own database, a one-off `airflow-init` job (sets up Airflow and creates your admin user), the Airflow webserver and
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

> **Already ran the pipeline before the move to Supabase?** Copy the local data across instead of starting
> fresh, so the history of earlier downloads (and the revisions they record) comes with it. With the
> containers up and part 6's `.venv` installed:
>
> ```bash
> bash migrations/002_copy_to_supabase.sh
> ```
>
> It copies the `raw` tables, checks the row counts match and runs `dbt build` in Supabase. Then continue
> with step 1 below; the refresh will skip downloads that are already loaded.

1. Open http://localhost:8080 and log in with `admin` and your `AIRFLOW_ADMIN_PASSWORD`.
2. Find the `geip_refresh` job. It starts **paused**: click the toggle on the left to unpause it. From now
   on it runs by itself every Monday at 06:00 UTC.
3. Don't wait for Monday: click the **▶ (Trigger DAG)** button on the right to run it now.
4. Click `geip_refresh` to watch it. After a few minutes the five steps (`fetch_wto`, `ingest_wto`,
   `fetch_eurostat`, `ingest_eurostat`, `dbt_build`) should all be green. A red step means something failed. See
   [What to do if something looks wrong](README.md#how-the-pipeline-works).

The data is now in Supabase. Browse it in the Supabase dashboard (*Table Editor*, then pick the `marts`
schema), or with `psql` (needs `psql`, for example from `brew install libpq`):

```bash
set -a; . ./.env; set +a
psql "$DATABASE_URL"
```

The `raw`, `staging`, `core` and `marts` schemas aren't exposed through Supabase's automatic REST API, which
only serves the `public` schema; they're only reachable with the database password.

## 5. Dashboard (Streamlit)

The dashboard is a Streamlit app, `dashboard/app.py`. It reads only the `marts` tables, through a read-only
database login, and is meant to be published on Streamlit Community Cloud (free).

### Create the read-only login (once)

The dashboard gets its own Postgres user, `dashboard_reader`, that can read `marts` and nothing else, so the
public app never holds your main database password. With `psql` installed (see part 4):

```bash
set -a; . ./.env; set +a
READER_PASSWORD=$(openssl rand -hex 24)
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -q -v reader_password="$READER_PASSWORD" \
     -f migrations/003_dashboard_reader.sql
mkdir -p .streamlit
echo "DASHBOARD_DATABASE_URL = \"postgresql://dashboard_reader.${SUPABASE_DB_USER#postgres.}:${READER_PASSWORD}@${SUPABASE_DB_HOST}:5432/postgres?sslmode=require\"" \
     > .streamlit/secrets.toml
```

`.streamlit/secrets.toml` is ignored by git. Running the SQL file again sets a new password (update
`secrets.toml` and the Cloud secret to match).

### Run it locally

Needs the `.venv` from part 6:

```bash
.venv/bin/pip install -r dashboard/requirements.txt
.venv/bin/streamlit run dashboard/app.py
```

It opens at http://localhost:8501. Data is cached for an hour; press **R** in the page (or *⋮ → Rerun*,
after *Clear cache*) to reload sooner.

### Publish it on Streamlit Community Cloud

1. Push the repository to GitHub (it can be private).
2. Sign in at https://share.streamlit.io with GitHub and click **Create app → Deploy a public app from
   GitHub**.
3. Choose the repository and branch, and set **Main file path** to `dashboard/app.py`.
4. Under **Advanced settings**, choose Python 3.12 and paste into **Secrets** the line from your local
   `.streamlit/secrets.toml`:
   ```toml
   DASHBOARD_DATABASE_URL = "postgresql://dashboard_reader.<project-ref>:<password>@<pooler host>:5432/postgres?sslmode=require"
   ```
5. Click **Deploy**. It installs `dashboard/requirements.txt` (not the pipeline's `requirements.txt`) and uses
   the light theme in `.streamlit/config.toml`. Every push to the branch redeploys it.

Free apps go to sleep after a few days without visitors; the next visitor clicks *Yes, get this app back up*
and waits about half a minute.

### Metabase (optional, local only)

Metabase still works for exploring the data on your own machine:

```bash
docker run -d --name metabase --restart unless-stopped -p 3000:3000 \
  -v metabase-data:/metabase-data -e MB_DB_FILE=/metabase-data/metabase.db \
  metabase/metabase
```

Open http://localhost:3000, create an account and add a **PostgreSQL** database with host `SUPABASE_DB_HOST`,
port `5432`, database `postgres`, user `SUPABASE_DB_USER`, password `SUPABASE_DB_PASSWORD` and SSL on. Build
charts on the tables in the **`marts`** schema.

## 6. Local development (optional)

Only needed if you want to change and run the pipeline code yourself, outside Airflow. The scripts and dbt
write to the same Supabase database as Airflow; the tests use the local `geip-db` container, so keep the
containers from part 3 running.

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

**`ingest_wto` fails with `SUPABASE_DB_HOST ... not set`**
The Supabase settings are missing from `.env` (part 2). Add them, run `docker compose up -d` so Airflow picks
them up, and clear the failed step.

**Supabase: `password authentication failed`, `Tenant or user not found`, or a timeout**
- `SUPABASE_DB_USER` must include the project ref (`postgres.abcdefghijkl`), not just `postgres`.
- `SUPABASE_DB_HOST` must be the *Session pooler* host, not `db.<ref>.supabase.co`.
- The project may be paused after a week without activity: click **Restore** in the Supabase dashboard.
- For dbt: you haven't run `set -a; . ./.env; set +a` in this terminal window.

**Tests: `password authentication failed for user "postgres"`**
- If you changed `GEIP_DB_PASSWORD` after the first `docker compose up`, the database still has the old one:
  Postgres only reads the password when the database is first created. Put the old password back, or change it
  inside the database:
  `docker compose exec geip-db psql -U postgres -c "ALTER USER postgres PASSWORD '<new password>'"`,
  then `docker compose up -d` so Airflow picks up the new password from `.env`.
