# Building a Market-Targeting Data Platform in a Week with Claude Code

**Short answer:** I built the Global Economic Intelligence Platform (GEIP) to answer one question for our startup: *which countries should we target for client acquisition?* Every Monday it downloads WTO data on each country's imports of telecommunications, computer and information services, keeps an exact copy of every download, turns it into clean tables with dbt, and puts it in Metabase dashboards. It took about a week, from November 26 to December 4, 2026, working with Claude Code. Most of that week went into how the data is stored, not into charts. The main idea: load the raw data once, exactly as it arrives, and build everything else from it with SQL that can be rerun at any time. Alongside the trade data, it carries a one-off survey of how many people speak English in each EU country, kept in the repo as a dbt seed because a new edition comes out only every several years.

It isn't a toy demo. It keeps the old value whenever the WTO revises a number. It runs about 45 data-quality checks on every refresh and fails loudly when one breaks. It runs entirely on a laptop with Docker, with no paid cloud services.

Here's how it went, including the parts I rebuilt more than once.

## What problem does GEIP solve?

Picking which countries to sell into is usually done on gut feel and a few headline numbers. We wanted something we could check and rerun: a ranking of countries by how much they already buy of the kind of services we sell from abroad, and how fast that is growing.

The WTO publishes exactly that. Its Balanced Trade in Services dataset (BaTiS) reports every country's imports of telecommunications, computer and information services, in US dollars, every year since 2005. A country that imports a lot of these services has buyers used to purchasing them from foreign providers. A country whose imports are climbing is a market that is opening up.

The data has its own problem: it changes. The WTO revises past years, and if you just download the latest figures and overwrite last week's, you lose track of what changed, when, and which download a dashboard number came from.

The brief was a beginner-friendly data engineering project with zero infrastructure budget:

- Ingest historical data, and keep raw responses and ingestion timestamps.
- Standardize country codes, indicators, units and periods into country, indicator and observation tables.
- Refresh on a schedule, support backfills, and keep previous values when the source revises them.
- Validate keys, units and date ranges, reconcile record counts, and make reruns idempotent.
- Show it all in a dashboard with filters for country and period.

The stack was suggested up front: Python, PostgreSQL, dbt Core, Apache Airflow, Metabase, pytest and Docker Compose. The brief also said to start with Python and PostgreSQL before adding orchestration and transformations. I followed that order, and it mattered more than I expected.

Here's the whole pipeline at a glance. Airflow runs the three steps in order every Monday, and Metabase reads what the last one builds.

```mermaid
flowchart LR
    WTO(["WTO Timeseries API<br/>BaTiS services imports"])

    subgraph AF["Airflow: geip_refresh, Mondays 06:00 UTC"]
        direction LR
        F["1. Fetch<br/><code>fetch_wto</code><br/>Download and check the JSON"]
        I["2. Load<br/><code>ingest_wto</code><br/>Copy rows into raw.*, as-is"]
        D["3. Build and check<br/><code>dbt_build</code><br/>staging → core → marts<br/>+ ~45 quality checks"]
        F --> I --> D
    end

    WTO --> F
    EB(["Eurobarometer 540 CSV<br/>English speakers, in the repo"]) -->|dbt seed| D
    D --> M[("Metabase<br/>dashboards on marts.*")]
```

The three steps of `geip_refresh`, from download to dashboard. The survey CSV skips fetch and load: `dbt build` loads it directly.

## Step 1: How did I get the data in?

`fetch_wto.py` makes one call to the WTO Timeseries API: indicator `BAT_BV_M`, service category `SI` (telecommunications, computer and information services), partner World, for Ireland, Italy, Norway, Poland, Sweden, Switzerland, the UK and the US, all years. That's 168 rows, about 120 KB of JSON.

A few rules made it safe to run unattended:

- Retry connection errors, timeouts, 429s and 5xx responses with exponential backoff. Fail immediately on other 4xx responses, such as a bad API key, since those won't fix themselves.
- Never log the request URL. The API key travels in it, and error messages are rewritten so it can't end up in Airflow's logs.
- Cap the download at 50 MB while streaming, and check that the response is JSON with a non-empty `Dataset` before writing anything.
- Write the new file under a temporary name, then swap it in. A failed download leaves last week's file untouched, and ingest carries on with that.

Every download is identified by a SHA-256 hash in `raw.files`. If a download with the same hash is already loaded, it's skipped. That one column is what makes reruns idempotent: the Monday job can be retried, re-triggered or run twice by accident, and nothing is loaded twice.

There's a twist. The hash isn't over the file's bytes but over the parsed rows, sorted. If the WTO ever reorders keys or changes whitespace, the data hasn't changed, and it shouldn't count as a new download that "revises" every number.

## Step 2: Why does all the logic live in dbt?

`ingest_wto.py` only fills two raw tables, exactly as the API gives them:

- `raw.files`: one row per distinct download, with its hash, status, and parsed and loaded row counts.
- `raw.wto_observations`: every row of every download, every field, including rows with no numeric value.

Each download loads in a single transaction. After the `COPY`, ingest counts the rows it just inserted and compares them to what it parsed. If they differ, the transaction rolls back and the download is marked `failed` with the error, so a half-loaded download can't reach dbt.

Everything else is dbt, in three layers:

- `staging`: views over the loaded downloads only. WTO numbers countries with numeric codes (`372` is Ireland), so a seed generated from the API's own `/reporters` list maps them to ISO3. Only partner World is kept, values go from million US$ to US$, and `stg_observation_version` numbers every value per country, indicator and year in load order. The newest version is the current value.
- `core`: `country`, `indicator`, `observation` (current values for the selected countries and years) and `observation_history` (a row each time a newer download changed a number).
- `marts`: three ready-to-chart tables for Metabase, shaped around the question. One long table with year-over-year change, for momentum. One wide table with a column per indicator, for trends. One with each country's latest figure and how many years behind it is, for ranking by market size without trusting stale numbers.

The selection lives in dbt vars: `countries`, `start_year`, `end_year` and `years` (default 10, ending at the latest year in the data). Widening the window to 2005 is a dbt rebuild, not a reload.

## Step 3: How does it run every week?

Docker Compose starts the project database, Airflow's own database, a one-off `airflow-init` job, the Airflow webserver and the scheduler. The repo is mounted into the containers, so the DAG imports `fetch_wto.py` and `ingest_wto.py` directly instead of copying them into an image.

The `geip_refresh` DAG runs Mondays at 06:00 UTC with three tasks: `fetch_wto`, `ingest_wto`, then `dbt_build`. Each starts only when the one before it succeeds. A missing API key fails `fetch_wto` straight away with a message saying so, instead of retrying three times. `dbt build` runs every test after building, so a failing check fails the task and shows up red in Airflow instead of quietly reaching a dashboard.

Backfills are just run parameters. Triggering with `{"start_year": 2005}` passes a wider window to dbt. Triggering with `{"force": true}` reloads a download that was already ingested.

The checks cover what the brief asked for and a few things I learned to worry about:

- Unique and not-null keys, and foreign keys between observations, countries, indicators and files.
- ISO3 country codes, years in range, known units, and values between 0 and US$1 trillion.
- Every WTO economy in the data maps to an ISO3 code. Otherwise its rows would silently vanish in staging.
- Every WTO value is in million US$, since staging multiplies by a million.
- Every observation traces back to a loaded download, and every loaded download's raw row count matches what was parsed.
- Every row in `observation_history` actually changed the value, and every mart has a unique grain.
- Every Eurobarometer country maps to ISO3, appears once, and has percentages between 0 and 100.

On the Python side, 34 pytest tests cover the fetch rules and the ingest behavior against a throwaway `geip_test` database, including running dbt against it.

## How did I add a source that almost never changes?

The WTO numbers say how much a country buys from abroad. They don't say whether we could talk to the buyers. For that I added the share of people who speak English in each EU country, from the European Commission's Special Eurobarometer 540 survey (2023). It covers 27 countries, from Ireland at 97% to Romania at 27%.

A survey like this comes out every several years, as a table in a PDF report. Writing a fetch script, an ingest script and an Airflow task for it would have been three new things to maintain for data that changes once or twice a decade. So it's a **dbt seed**: a CSV in `dbt/seeds/eurobarometer_english_2023.csv`, committed to the repo, that `dbt build` loads into a table on every run. Updating it means editing the CSV and committing it.

From there it joins the same path as the WTO data:

- `stg_eurobarometer_observation` turns the CSV's three percentage columns (total, mother tongue, other language) into one row per country, indicator and year. The survey uses Eurostat country codes (`EL` is Greece, not `GR`), so an existing Eurostat-to-ISO3 seed maps them.
- The three indicators get codes like `EB.ENGLISH.TOTAL.PC_RESP` and the unit "% of respondents", and land in `core.observation` next to the WTO figures.
- The wide mart has a new `english_speakers_pct` column, so a Metabase chart can put import volume and English reach side by side.
- A test checks that every country code maps to ISO3, no country appears twice, and every percentage is between 0 and 100.

Choosing a seed means giving up some of the guarantees the WTO data has, and I'd rather say so than pretend otherwise:

- **No download to trace back to.** Seed rows have no `file_id` or ingestion time. Their record is the CSV's git history.
- **No revision tracking.** Editing a value replaces it. `observation_history` won't show the change, but `git log` on the CSV will.
- **It ages out.** `core.observation` keeps the last 10 years by default, so the 2023 figures drop out around 2033 unless a newer survey has been added.

For a source that's small, published by hand and rarely updated, that's the right trade. For anything that changes weekly, it isn't.

## What went wrong, and what did I learn?

### Widening the selection did nothing

When ingest still applied the country and year selection, I widened it. The files hadn't changed, so their hashes matched, so ingest skipped them. No error, no new rows.

I patched it first by comparing every selected value against what was already loaded. That worked, but it was the wrong place for the logic. Moving the selection into dbt removed the problem entirely: raw always holds everything, and the selection is just a filter in SQL.

### The environment variable nobody set

The Airflow ingest task kept failing inside its container. The code was reading `GEIP_DATABASE_URL`, but Compose, the tests and the docs all set `DATABASE_URL`. The code fell back to `localhost`, which inside a container is the container itself.

Nothing about this was hard to fix. But it ran fine on my machine every time, because my shell happened to have the right settings. Now there's one password, `GEIP_DB_PASSWORD`, in `.env`, and every connection string is built from it. It must be letters and digits only, because it's pasted into URLs where `@` or `/` would break them.

### The dashboard I built and deleted

Before Metabase, I built a Streamlit dashboard: filters, a chart grid, log scale, CSV download, friendly errors when the database was empty. It was good. It was also about 300 lines of code and tests to maintain that the brief never asked for, since Metabase was already in the suggested stack.

I deleted it. What replaced it is a `marts` schema shaped for Metabase, so building a chart is picking a table and a column, not writing SQL. When building is cheap, it's easy to build the wrong thing well.

## How can you build a data pipeline like this as one person?

- **Start from the question.** "Which countries should we target?" picked the source, the indicator and the mart shapes.
- **Keep the raw data exactly as it arrived.** Every later decision can be changed and rebuilt. A value you overwrote can't be recovered.
- **Match the machinery to how often the data changes.** A weekly API gets fetch, load and revision tracking. A survey published every few years gets a CSV in the repo.
- **Make reruns boring.** Hash the inputs, load each download in one transaction, and swap files in only after they're checked. Then retries are free.
- **Put each decision in one place.** Python downloads and loads. SQL decides what's current, what's selected and what changed.
- **Make bad data fail the run.** A red task in Airflow is cheap. A wrong number on a dashboard someone already trusted is not.
- **Follow the order in the brief.** Python and Postgres first, then orchestration, then transformations. Each layer was easier to add because the one below it already worked.
- **Run it where it will actually run.** Some bugs only appeared inside Docker, never in my terminal.

## Frequently asked questions

### Does the dashboard tell us which country to pick?

No, it gives a shortlist. ICT services imports measure what a country buys from abroad, not its whole ICT market, and they say nothing about competition, regulation or how easy a market is to sell into. The dashboard shows where demand is large and growing. The rest is still our call.

### Why load raw downloads instead of calling the API every time?

Because the raw downloads are the record. Every WTO number in the marts traces back to a `file_id`, a hash and the time it was ingested. If a number looks wrong, you can find the exact download it came from. The Eurobarometer figures are the exception: they come from a CSV in the repo, so their record is the git history of that file.

### How are revisions tracked?

Every value from every loaded download stays in `raw.wto_observations`. The WTO doesn't publish a release date for this dataset, so dbt orders the versions of each country, indicator and year by load order. The newest is the current value in `core.observation`. Every change between versions becomes a row in `core.observation_history` with the old value, the new value and both downloads.

### Is it safe to run the pipeline twice?

Yes. Unchanged downloads are recognized by hash and skipped, each download loads atomically, and dbt rebuilds its tables from raw every time. Running it twice gives the same result as running it once.

### What does it cost to run?

Nothing beyond a laptop. PostgreSQL, Airflow, dbt Core and Metabase are all free and run locally in Docker. The only network calls are to the WTO API, which needs a free key.

### What's next?

More countries and more service categories, so the ranking covers every market we could sell into. Both are query parameters in `fetch_wto.py`; the staging models already build an indicator code for any WTO indicator and service category, and each new one needs a unit and a mart column. When the next Eurobarometer language survey comes out, its rows go into the same seed with the new survey year; the duplicate check will need to look at country and year together then. After that, anomaly detection on top of the revision history.
