# Building Target Market Finder in a Week with Claude Code

**Short answer:** I built Target Market Finder, a small data pipeline and dashboard, to answer one question for our startup: *which countries should we target for client acquisition?* Every Monday it downloads WTO data on each country's imports of telecommunications, computer and information services, plus Eurostat data on how many people sell online, keeps an exact copy of every download, turns it into clean tables with dbt, and shows them in Metabase. A Eurobarometer survey of English speakers per EU country rides along as a dbt seed. It took about a week (November 26 to December 4, 2026), runs entirely on a laptop with Docker, and costs nothing.

## Who is this project for?

It's a good first project for a data engineer whose background is app engineering. If you've built web apps, you already know most of what it takes:

- **SQL carries over directly.** The joins, `GROUP BY`s, window functions and constraints you write for an app backend are the same ones that do the real work here. Every dbt model is just a `SELECT`. What changes is the mindset: instead of reading and writing single rows for a request, you rebuild whole tables from raw data, and you check them with tests.
- **The Python is familiar.** Calling an API with retries, streaming a download, loading rows in a transaction: that's ordinary backend code.
- **The new parts are small and learnable.** Airflow is a scheduler that runs your scripts in order. dbt is SQL files with dependencies and tests. Metabase is a dashboard you point at a schema.

The stack (Python, PostgreSQL, dbt Core, Airflow, Metabase, pytest, Docker Compose) was suggested up front, along with an order: Python and Postgres first, then orchestration and transformations. Following that order is what made it manageable.

## How does it work?

```mermaid
flowchart LR
    WTO(["WTO Timeseries API<br/>ICT services imports"])
    ES(["Eurostat API<br/>selling online, %"])

    subgraph AF["Airflow: geip_refresh, Mondays 06:00 UTC"]
        direction LR
        FW["fetch_wto"] --> IW["ingest_wto"]
        FE["fetch_eurostat"] --> IE["ingest_eurostat"]
        D["dbt_build<br/>staging → core → marts<br/>+ quality checks"]
        IW --> D
        IE --> D
    end

    WTO --> FW
    ES --> FE
    EB(["Eurobarometer 540 CSV<br/>English speakers, in the repo"]) -->|dbt seed| D
    D --> M[("Metabase<br/>dashboards on marts.*")]
```

1. **Fetch.** One API call per source, for Denmark, France, Germany, Ireland, Italy, Norway, Poland, Sweden, Switzerland and the UK. Retries transient errors, fails fast on bad keys, never logs the API key, and swaps the new file in only after it's checked.
2. **Load.** Ingest copies every row into `raw.*` exactly as received, in one transaction, and checks the row count before committing. Each download is identified by a hash of its sorted rows, so an unchanged download is skipped. Running the job twice is harmless.
3. **Transform and test.** All logic lives in dbt. `staging` maps country codes to ISO3 and units to US$, and numbers each value's versions in load order. `core` holds countries, indicators, current observations and `observation_history` (every revision the WTO made). `marts` holds three tables shaped for Metabase charts. `dbt build` runs the quality checks (keys, ISO3 mapping, units, value ranges, row-count reconciliation), so bad data turns the Airflow task red instead of reaching a dashboard.

Backfills are run parameters: `{"start_year": 2005}` widens the window in dbt, `{"force": true}` reloads a download.

The Eurobarometer survey comes out every several years, so it's a CSV committed to the repo instead of a fetch-and-load pipeline. The trade-off: no download to trace it to and no revision history beyond `git log`.

## Why Postgres and not a data warehouse?

Data engineers usually load analytics data into a warehouse such as Snowflake, BigQuery, Redshift or Databricks. Warehouses store data by column and keep storage and compute separate, so a query that scans billions of rows stays fast, and many analysts can query at once. You pay for that by the query or by the hour.

None of that applies here. Each weekly download is a few hundred rows, and the biggest mart is about 270. Postgres handles millions of rows comfortably, so this project is several orders of magnitude away from where a warehouse starts to pay off. Postgres is free, runs in Docker next to Airflow, and it's the database app engineers already know. dbt works the same way on both. The models are plain SQL, so moving to a warehouse later mostly means swapping the dbt adapter and fixing a few dialect differences.

Move when the data gets big, not because "real" data teams use a warehouse. The signs are tables in the hundreds of millions of rows, full-table scans that take minutes, many people running heavy queries at once, or the rest of the company's data already living in a warehouse you need to join against.

## What went wrong?

- **Widening the selection did nothing.** Ingest filtered countries and years, so a wider selection produced the same file hash and was skipped. Moving the selection into dbt fixed it: raw holds everything, and selection is a SQL filter.
- **An environment variable nobody set.** The code read `GEIP_DATABASE_URL`; everything else set `DATABASE_URL`. It fell back to `localhost`, which inside a container is the container itself. It worked on my machine, so I only found it in Docker.
- **A dashboard I built and deleted.** A polished Streamlit app, about 300 lines nobody asked for, since Metabase was already in the stack. When building is cheap, it's easy to build the wrong thing well.

## What would I tell someone starting out?

- **Start from the question.** It picks the sources, the indicators and the table shapes.
- **Keep raw data exactly as it arrived.** Every later decision can be rebuilt. An overwritten value can't.
- **Match the machinery to how often the data changes.** Weekly API: fetch, load, revision tracking. Survey every few years: a CSV in the repo.
- **Lean on the SQL you already know.** Python downloads and loads; SQL decides what's current, selected and changed.
- **Make bad data fail the run,** and **run it where it will actually run.**

## FAQ

**Does it tell us which country to pick?** No, it gives a shortlist. ICT services imports show demand from abroad, not competition or regulation.

**Is it safe to run twice?** Yes. Downloads are deduplicated by hash, load atomically, and dbt rebuilds from raw every time.

**What does it cost?** Nothing beyond a laptop. The WTO API needs a free key; Eurostat needs none.

**What's next?** More countries and service categories, the next Eurobarometer survey when it's published, and anomaly detection on the revision history.
