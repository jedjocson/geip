# Setup guide

This guide takes you from a fresh Mac to a running pipeline and dashboard. Follow parts 1–5 in order. Part 6
is only for people who want to change the pipeline code. For what the pipeline does, see
[How the pipeline works](README.md#how-the-pipeline-works) in the README.

Nothing runs on your machine once it's set up, and nothing needs a paid service:

| What | Where | Used for |
|---|---|---|
| Supabase (PostgreSQL) | `<region>.pooler.supabase.com` | The project's data |
| GitHub Actions | the repository's **Actions** tab | Runs the weekly refresh (fetch → load → dbt) |
| Streamlit dashboard | Streamlit Community Cloud (http://localhost:8501 locally) | The dashboard (part 5) |
| `geip-db` (PostgreSQL in Docker) | `localhost:5433` | Only the throwaway `geip_test` database for the tests (part 6) |

## 1. What you need first

- **A GitHub account** with the repository in it (your own copy, or write access to this one). The refresh
  runs there.
- **git**, to clone the repository. Running `git --version` in Terminal offers to install it if it's missing.
- **psql** and the **GitHub CLI**, for parts 3–5: `brew install libpq gh`, then `brew link --force libpq` and
  `gh auth login`.
- Only for part 6: **Python 3.12** (`brew install python@3.12`) and **Docker Desktop**
  ([download](https://www.docker.com/products/docker-desktop/)) for the test database.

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
   (Not *Direct connection*: it only works over IPv6, which GitHub Actions and many networks don't have.)
   It shows a URL like
   `postgresql://postgres.abcdefghijkl:[YOUR-PASSWORD]@aws-0-eu-central-1.pooler.supabase.com:5432/postgres`.

The free plan pauses a project after a week without activity. The weekly refresh keeps it awake;
if it ever pauses, click **Restore** in the Supabase dashboard.

### Fill in `.env`

`.env` holds the same settings for running things from your own machine (parts 3, 5 and 6). Open it in an
editor and replace each `<...>` value:

| Setting | What to put |
|---|---|
| `SUPABASE_DB_HOST` | The host from the Session pooler URL, e.g. `aws-0-eu-central-1.pooler.supabase.com` |
| `SUPABASE_DB_USER` | The user from that URL, `postgres.` followed by your project ref, e.g. `postgres.abcdefghijkl` |
| `SUPABASE_DB_PASSWORD` | The database password from step 1 |
| `GEIP_DB_PASSWORD` | Only for the tests (part 6): a password you choose for the local test database. **Letters and digits only.** |
| `WTO_API_KEY` | Your WTO API key. Sign up at https://apiportal.wto.org, subscribe to the Timeseries API, and copy the primary key from https://apiportal.wto.org/profile. Required: without it the refresh fails at its first step. |

Leave the other settings (`SUPABASE_DB_PORT`, `SUPABASE_DB_NAME`, `DATABASE_URL`, `TEST_DATABASE_URL`) as
they are; the URLs are built from the values above.

`.env` is ignored by git, so your passwords stay on your machine.

## 3. Give GitHub Actions the secrets

The refresh runs on GitHub, so it needs the WTO key and the Supabase login as **repository secrets**. GitHub
stores them encrypted and hides them in the run logs. From the repository folder:

```bash
set -a; . ./.env; set +a
printf %s "$WTO_API_KEY"          | gh secret set WTO_API_KEY
printf %s "$SUPABASE_DB_HOST"     | gh secret set SUPABASE_DB_HOST
printf %s "$SUPABASE_DB_USER"     | gh secret set SUPABASE_DB_USER
printf %s "$SUPABASE_DB_PASSWORD" | gh secret set SUPABASE_DB_PASSWORD
gh secret list
```

Or add them by hand under *Settings → Secrets and variables → Actions → New repository secret*. If you change
one of these values later, update the secret too.

### Slack notifications (optional)

After each refresh, `notify_slack.py` posts to a Slack channel **only if the dashboard's wide mart
(`marts.mart_country_year_wide`) has new or revised values** since the last notification. A week where WTO
and Eurostat published nothing new stays quiet, and so does a backfill run (`start_year` set). The message
counts new and revised values per indicator and lists the biggest revisions. To turn it on:

1. In Slack, create an app at https://api.slack.com/apps (*From scratch*), open **Incoming Webhooks**, switch
   it on, click **Add New Webhook to Workspace** and pick the channel.
2. Copy the webhook URL (`https://hooks.slack.com/services/...`) and save it as a secret:
   `gh secret set SLACK_WEBHOOK_URL` (paste the URL when asked).

Without the secret the step only writes the message to the run log. The notifier
compares the mart with a copy it keeps in `notify.mart_country_year_wide_snapshot`; the first run only takes
that copy. To preview the message locally: `python notify_slack.py --dry-run`. To force a test message,
delete some rows from the snapshot (e.g. `DELETE FROM notify.mart_country_year_wide_snapshot WHERE year = 2023`)
and run the workflow: they come back as new values.

## 4. Load the data for the first time

> **Already ran the pipeline before the move to Supabase?** Copy the local data across instead of starting
> fresh, so the history of earlier downloads (and the revisions they record) comes with it. With the old
> `geip-db` container running (`docker compose up -d`) and part 6's `.venv` installed:
>
> ```bash
> bash migrations/002_copy_to_supabase.sh
> ```
>
> It copies the `raw` tables, checks the row counts match and runs `dbt build` in Supabase. Then continue
> with step 1 below; the refresh will skip downloads that are already loaded.

The workflow lives in `.github/workflows/refresh.yml`. GitHub only schedules it, and only shows its **Run
workflow** button, once it's on the repository's default branch (`main`).

1. Open the repository on GitHub and click **Actions → Weekly refresh**. From now on it runs by itself every
   Monday at 06:00 UTC.
2. Don't wait for Monday: click **Run workflow**, keep the branch as `main` and click the green button. (Or
   run `gh workflow run refresh.yml`.)
3. Click the run to watch it. After a few minutes the three jobs (`load (wto)`, `load (eurostat)`,
   `dbt-build`) should all have green ticks. A red cross means something failed: click the job to see its log,
   and see [What to do if something looks wrong](README.md#how-the-pipeline-works).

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
   GitHub**. Once it's deployed, make it private (**Share → Who can view this app → Only specific people**)
   and invite the people who need it: the Leads page shows companies' phone numbers and email addresses.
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

### Leads (by hand, optional)

The **Leads** page (`dashboard/pages/leads.py`) lists the companies from People Data Labs, each with its
LinkedIn link, and which of them we found a way to contact. Nothing here runs in the weekly refresh; run these
steps from the repository folder whenever you want a new or updated list (setup as in part 6, plus the
`SNOWFLAKE_*`, `SERPAPI_API_KEY` and `FIRECRAWL_API_KEY` lines in `.env`):

1. `.venv/bin/python fetch_pdl.py` saves the companies to `datasources/pdl/companies.csv`.
2. `.venv/bin/python fetch_serpapi.py` searches Google through SerpApi for every company: two searches per
   company (a web search and a Google Maps search), saved to `datasources/serpapi/`. Companies searched before
   are skipped, so if a run stops at SerpApi's limit (the free plan allows 50 searches an hour and 250 a
   month), run it again later and it carries on. `--older-than 90` searches again results older than 90 days;
   `--max-queries` caps the searches per run (default 50).
3. `.venv/bin/python ingest_leads.py` loads the files into Supabase. Run it after any of the steps above;
   unchanged files are skipped.
4. `dbt build --project-dir dbt --profiles-dir dbt --select +mart_leads` rebuilds `marts.mart_leads` (or wait for
   Monday's refresh). The dashboard picks it up within an hour.
5. `.venv/bin/python fetch_firecrawl.py` scrapes the websites step 4 found (`marts.mart_leads.found_website`,
   read through `DATABASE_URL`) through Firecrawl: the home page and one contact page each, one credit per page,
   saved to `datasources/firecrawl/`. Sites already scraped for the same website are skipped; if a run stops
   at the credit limit (the free plan has 1,000 a month), run it again later. `--older-than 90` scrapes again
   files older than 90 days; `--max-pages` caps the credits per run (default 200). Then repeat steps 3 and 4.

`datasources/` is gitignored, so the lead files stay on your machine and in Supabase; keep it that way, as the
repository is public.

**Or on GitHub Actions.** The **Leads** workflow (`.github/workflows/leads.yml`) runs the same steps, 1 to 5
and then 3 and 4 again, but only when you start it: **Actions → Leads → Run workflow**, or
`gh workflow run leads.yml`. It never runs on a schedule. Its inputs are the searches and credits it may spend
(`max_queries`, default 50; `max_pages`, default 200), `older_than` (days) and `skip_firecrawl`. The runner
starts empty each time, so the fetchers skip what is already in Supabase (`--skip-loaded`), not just what is on
disk. Workflow logs of a public repository are public, so the fetchers there log PDL ids only
(`--redact-logs`), and the lead files are never uploaded or cached. Besides the `SUPABASE_DB_*` secrets of
part 3, add these repository secrets:

| Secret | Value |
|---|---|
| `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_USER`, `SNOWFLAKE_WAREHOUSE` | as in `.env` |
| `SNOWFLAKE_PRIVATE_KEY` | the contents of the `.p8` file (or set `SNOWFLAKE_PASSWORD` instead) |
| `SNOWFLAKE_PRIVATE_KEY_PASSPHRASE`, `SNOWFLAKE_ROLE`, `SNOWFLAKE_DATABASE`, `SNOWFLAKE_SCHEMA` | optional, as in `.env` |
| `SERPAPI_API_KEY`, `FIRECRAWL_API_KEY` | as in `.env` |

A run that stops at SerpApi's hourly limit or Firecrawl's credits still loads and builds what it got, and is
marked failed; start it again later and it carries on.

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

Only needed if you want to change and run the pipeline code yourself. The scripts and dbt write to the same
Supabase database as the weekly refresh; the tests use a local Postgres container instead.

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

The database tests delete and recreate schemas, so they never touch Supabase: they use a throwaway
`geip_test` database in a local Postgres container. With Docker Desktop running, start it and create the
database once:

```bash
docker compose up -d
docker compose exec geip-db createdb -U postgres geip_test
```

The container restarts whenever Docker starts.

Then:

```bash
.venv/bin/pytest tests
```

Without `geip_test` the database tests are skipped, not failed.

## 7. Troubleshooting

**No *Run workflow* button, or the refresh never runs on Mondays**
GitHub only runs scheduled workflows, and only offers *Run workflow*, for workflows on the default branch
(`main`). Merge `.github/workflows/refresh.yml` into `main`. In a public repository GitHub also turns schedules
off after 60 days without any commits; re-enable it with **Enable workflow** on the *Weekly refresh* page.

**A job fails at *Check secrets* with `Missing repository secrets`**
Add the secrets it names (part 3), then click **Re-run failed jobs**.

**`load (wto)` fails at *Fetch* with `WTO_API_KEY is not set` or a `401`**
The `WTO_API_KEY` secret is missing, wrong or not subscribed to the Timeseries API. Fix it (part 3) and re-run.

**Supabase: `password authentication failed`, `Tenant or user not found`, or a timeout**
- `SUPABASE_DB_USER` must include the project ref (`postgres.abcdefghijkl`), not just `postgres`.
- `SUPABASE_DB_HOST` must be the *Session pooler* host, not `db.<ref>.supabase.co`.
- The project may be paused after a week without activity: click **Restore** in the Supabase dashboard.
- Check the repository secrets match `.env` (part 3).
- For dbt on your machine: you haven't run `set -a; . ./.env; set +a` in this terminal window.

**`Cannot connect to the Docker daemon` / `docker: command not found` (tests only)**
Docker Desktop isn't running (or isn't installed). Open it, wait until it says it's running, and try again.

**`port is already allocated` / `address already in use` (tests only)**
Something else is using port 5433. Find it with `lsof -i :5433` and stop it, or stop the old container with
`docker ps` and `docker stop <name>`.

**Tests: `password authentication failed for user "postgres"`**
If you changed `GEIP_DB_PASSWORD` after the first `docker compose up`, the database still has the old one:
Postgres only reads the password when the database is first created. Put the old password back, or change it
inside the database:
`docker compose exec geip-db psql -U postgres -c "ALTER USER postgres PASSWORD '<new password>'"`.
