# Building Target Market Finder in a Week with Claude Code

**Short answer:** I built Target Market Finder, a small data pipeline and dashboard, to answer one question for our startup: *which countries should we target for client acquisition?* Every Monday a GitHub Actions workflow downloads WTO data on each country's imports of telecommunications, computer and information services, plus four Eurostat datasets: how many people sell online, the ICT sector's share of each economy's gross value added, how many enterprises use AI, and what an hour of work costs in information and communication. It keeps an exact copy of every download in a Supabase Postgres database, turns it into clean tables with dbt, and a Streamlit dashboard shows them online. Two small reference tables ride along as dbt seeds: a Eurobarometer survey of English speakers per EU country, and each country's time zone, which tells us how many working hours it shares with our team in Manila. The first version took about a week (November 26 to December 4, 2026) and ran on a laptop with Docker. Moving it online took a few more days. It costs nothing: every service is on a free plan.

## Who is this project for?

It's a good first project for a data engineer whose background is app engineering. If you've built web apps, you already know most of what it takes:

- **SQL carries over directly.** The joins, `GROUP BY`s, window functions and constraints you write for an app backend are the same ones that do the real work here. Every dbt model is just a `SELECT`. What changes is the mindset: instead of reading and writing single rows for a request, you rebuild whole tables from raw data, and you check them with tests.
- **The Python is familiar.** Calling an API with retries, streaming a download, loading rows in a transaction: that's ordinary backend code.
- **The new parts are small and learnable.** A scheduler runs your scripts in order. dbt is SQL files with dependencies and tests. The dashboard is a Python script that reads one schema.

The suggested stack (Python, PostgreSQL, dbt Core, Airflow, Metabase, pytest, Docker Compose) came with an order: Python and Postgres first, then orchestration and transformations. Following that order is what made it manageable. Once it worked, I swapped the parts that only ran on my laptop: Postgres moved to Supabase, Airflow became a GitHub Actions workflow, and Metabase gave way to a Streamlit app other people can open. The pipeline code barely changed.

## How does it work?

```mermaid
flowchart LR
    WTO(["WTO Timeseries API<br/>ICT services imports"])
    ES(["Eurostat API<br/>selling online, %<br/>ICT sector share of GVA, %<br/>enterprises using AI, %<br/>ICT labour cost, EUR/hour"])

    subgraph GA["GitHub Actions: weekly refresh, Mondays 06:00 UTC"]
        direction LR
        FW["fetch_wto"] --> IW["ingest_wto"]
        FE["fetch_eurostat"] --> IE["ingest_eurostat"]
        D["dbt build<br/>staging → core → marts<br/>+ quality checks"]
        IW --> D
        IE --> D
    end

    WTO --> FW
    ES --> FE
    EB(["Eurobarometer 540 CSV<br/>English speakers, in the repo"]) -->|dbt seed| D
    TZ(["Country time zones CSV<br/>capital's IANA zone, in the repo"]) -->|dbt seed| D
    D --> DB[("Supabase Postgres<br/>raw, core, marts")]
    DB -->|read-only login| S["Streamlit dashboard<br/>on Community Cloud"]
```

1. **Fetch.** One API call per dataset, for Denmark, France, Germany, Ireland, Italy, Norway, Poland, Sweden, Switzerland and the UK. Retries transient errors, fails fast on bad keys, never logs the API key, and swaps the new file in only after it's checked. Eurostat has four datasets, one file each: `tin00098` (people selling goods or services online), `isoc_bde15ag` (the ICT sector's share of gross value added, as a total and split into manufacturing and services), `isoc_eb_ain2` (enterprises with 10 or more employees that use AI; Eurostat has no figures for Switzerland or the UK) and `lc_lci_lev` (hourly labour costs in information and communication, in euros). One failing doesn't stop the other.
2. **Load.** Ingest copies every row into `raw.*` exactly as received, in one transaction, and checks the row count before committing. Each download is identified by a hash of its sorted rows, so an unchanged download is skipped. Running the job twice is harmless. WTO and Eurostat load in parallel.
3. **Transform and test.** All logic lives in dbt, which runs only once both sources have loaded. `staging` maps country codes to ISO3 and units to US$, and numbers each value's versions in load order. `core` holds countries, indicators, current observations and `observation_history` (every revision the WTO made). `marts` holds four tables shaped for the dashboard, one of them the working-hours overlap between Manila and each country. `dbt build` runs the quality checks (keys, ISO3 mapping, units, value ranges, row-count reconciliation), so bad data fails the workflow run instead of reaching the dashboard.
4. **Show.** The Streamlit app reads only `marts`, through a database login that can do nothing but `SELECT` from it, so the public app never holds the main password. It shows a shortlist ranked by a score sales can tune (a 0-5 weight per indicator, kept in the URL), market size against momentum, ranked bars and trends, and each country's workday on the Manila clock, with country and period filters.

Backfills are inputs when you start the workflow by hand: `start_year: 2005` widens the window in dbt, `force` reloads a download.

The Eurobarometer survey comes out every several years, so it's a CSV committed to the repo instead of a fetch-and-load pipeline. The trade-off: no download to trace it to and no revision history beyond `git log`.

Working-hours overlap with the Philippines is a country attribute, not a yearly series, so it doesn't go through `observation`. A seed maps each country to its capital's time zone and a dbt model asks Postgres when a 9-5 day in Manila and a 9-5 day there overlap, on a fixed January and July date: Europe changes its clocks and the Philippines doesn't. The answer is small everywhere, 0 hours for Ireland and Portugal in winter up to 3 for Eastern Europe in summer, which is the point: a team on a standard Manila day shares at most the first few hours of a European client's morning.

## Why Postgres and not a data warehouse?

Data engineers usually load analytics data into a warehouse such as Snowflake, BigQuery, Redshift or Databricks. Warehouses store data by column and keep storage and compute separate, so a query that scans billions of rows stays fast, and many analysts can query at once. You pay for that by the query or by the hour.

None of that applies here. Each weekly download is a few hundred rows, and so is the biggest mart. Postgres handles millions of rows comfortably, so this project is several orders of magnitude away from where a warehouse starts to pay off. Supabase hosts Postgres for free, and it's the database app engineers already know. dbt works the same way on both. The models are plain SQL, so moving to a warehouse later mostly means swapping the dbt adapter and fixing a few dialect differences.

Move when the data gets big, not because "real" data teams use a warehouse. The signs are tables in the hundreds of millions of rows, full-table scans that take minutes, many people running heavy queries at once, or the rest of the company's data already living in a warehouse you need to join against.

## Why GitHub Actions and not Airflow?

Airflow is the standard tool, and it taught me how a pipeline is put together: tasks, dependencies, retries, backfills. But it needs a machine running all the time, and here that was my laptop. The refresh is four scripts, once a week. A GitHub Actions workflow keeps the same shape (both sources load in parallel, dbt runs after both succeed, one run at a time) and runs on GitHub's machines for free. Airflow earns its keep with many pipelines, complex dependencies between them, or a team watching runs in one place.

## What went wrong?

- **Widening the selection did nothing.** Ingest filtered countries and years, so a wider selection produced the same file hash and was skipped. Moving the selection into dbt fixed it: raw holds everything, and selection is a SQL filter.
- **An environment variable nobody set.** The code read `GEIP_DATABASE_URL`; everything else set `DATABASE_URL`. It fell back to `localhost`, which inside a container is the container itself. It worked on my machine, so I only found it in Docker.
- **A dashboard I built, deleted and built again.** I wrote a Streamlit app nobody asked for, then deleted it, since Metabase was already in the stack. A week later the dashboard had to be online, Metabase only ran on my laptop, and Streamlit came back. When building is cheap, it's easy to build the right thing at the wrong time.
- **The dashboard lost access to its own data.** The read-only login relied on a Postgres "default privileges" rule to read the tables dbt recreates on every build. That rule disappeared, and after the next build the live app failed with `InsufficientPrivilege`. Now dbt grants access again at the end of every run, so the fix doesn't depend on a one-off setup step staying in place.

## What would I tell someone starting out?

- **Start from the question.** It picks the sources, the indicators and the table shapes.
- **Keep raw data exactly as it arrived.** Every later decision can be rebuilt. An overwritten value can't.
- **Match the machinery to how often the data changes.** Weekly API: fetch, load, revision tracking. Survey every few years: a CSV in the repo. Time zones: a seed, plus the time zone database Postgres already ships. Four scripts a week: a workflow file, not a scheduler cluster.
- **Lean on the SQL you already know.** Python downloads and loads; SQL decides what's current, selected and changed.
- **Make bad data fail the run,** and **run it where it will actually run.**

## FAQ

**Does it tell us which country to pick?** No, it gives a shortlist. The score only reflects the weights sales chooses, and it ranks countries against each other, not against an absolute bar. ICT services imports show demand from abroad, not competition or regulation. A large ICT sector can mean tech-savvy buyers, but also strong local suppliers, and Ireland's share is inflated by multinationals booking profits there.

**Is it safe to run twice?** Yes. Downloads are deduplicated by hash, load atomically, and dbt rebuilds from raw every time.

**What does it cost?** Nothing. Supabase, GitHub Actions and Streamlit Community Cloud are all on free plans. The WTO API needs a free key; Eurostat needs none. The one catch: a free Streamlit app goes to sleep after a few days without visitors, and the next visitor waits about half a minute.

**What's next?** More countries and service categories, a shifted Manila schedule for the overlap (the workday hours are already dbt variables), the next Eurobarometer survey when it's published, and anomaly detection on the revision history.
