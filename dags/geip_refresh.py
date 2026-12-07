"""Weekly refresh of the GEIP WTO and Eurostat data.

    fetch_wto       ->  ingest_wto       \
                                          ->  dbt_build (staging, core, marts + tests)
    fetch_eurostat  ->  ingest_eurostat  /

The repo is mounted at /opt/geip and on PYTHONPATH (see docker-compose.yml), so
this calls the fetch_*.py and ingest_*.py scripts directly. All are idempotent: unchanged
downloads are skipped, so retries and manual re-triggers are safe. dbt_build runs only
when both sources loaded.

Trigger with config to backfill, e.g. {"start_year": 2005} or {"force": true}.
"""

from __future__ import annotations

from datetime import timedelta

import pendulum
from airflow.decorators import dag, task
from airflow.exceptions import AirflowFailException
from airflow.models.param import Param
from airflow.operators.bash import BashOperator

SUPABASE_VARS = ("SUPABASE_DB_HOST", "SUPABASE_DB_USER", "SUPABASE_DB_PASSWORD")


def require_supabase() -> None:
    """Fail without retrying if .env doesn't say which Supabase database to write to."""
    import os

    missing = [v for v in SUPABASE_VARS if not os.environ.get(v, "").strip()]
    if missing:
        raise AirflowFailException(f"{', '.join(missing)} not set: add to .env and run docker compose up -d")


@dag(
    dag_id="geip_refresh",
    schedule="0 6 * * 1",  # Mondays 06:00 UTC
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    params={
        "start_year": Param(None, type=["null", "integer"], description="first year dbt builds into core (default: last 10 years)"),
        "force": Param(False, type="boolean", description="reload a raw download already ingested"),
    },
    default_args={"owner": "geip"},
    tags=["geip", "wto", "eurostat"],
)
def geip_refresh():
    @task(retries=3, retry_delay=timedelta(minutes=10), retry_exponential_backoff=True)
    def fetch_wto() -> None:
        import os

        import fetch_wto

        if not os.environ.get(fetch_wto.KEY_ENV, "").strip():
            raise AirflowFailException(f"{fetch_wto.KEY_ENV} is not set: add it to .env and run docker compose up -d")
        fetch_wto.fetch()  # keeps the previous file on failure; raising lets Airflow retry

    @task(retries=1, retry_delay=timedelta(minutes=5))
    def ingest_wto(params=None) -> None:
        import ingest_wto

        require_supabase()
        argv = ["--no-fetch"]
        if params.get("force"):
            argv.append("--force")
        status = ingest_wto.main(argv)
        if status:
            raise RuntimeError(f"ingest_wto.py exited with status {status}")

    @task(retries=3, retry_delay=timedelta(minutes=10), retry_exponential_backoff=True)
    def fetch_eurostat() -> None:
        import fetch_eurostat

        fetch_eurostat.fetch()  # keeps the previous file on failure; raising lets Airflow retry

    @task(retries=1, retry_delay=timedelta(minutes=5))
    def ingest_eurostat(params=None) -> None:
        import ingest_eurostat

        require_supabase()
        argv = ["--no-fetch"]
        if params.get("force"):
            argv.append("--force")
        status = ingest_eurostat.main(argv)
        if status:
            raise RuntimeError(f"ingest_eurostat.py exited with status {status}")

    # Builds staging, core and marts from the raw tables, then runs every dbt test. A failing
    # test fails the task, so bad data is flagged here instead of reaching the dashboard.
    dbt_build = BashOperator(
        task_id="dbt_build",
        bash_command=(
            "/opt/airflow/dbt-venv/bin/dbt build "
            "--project-dir /opt/geip/dbt --profiles-dir /opt/geip/dbt "
            "{% if params.start_year %}--vars '{start_year: {{ params.start_year }}}'{% endif %}"
        ),
        retries=1,
        retry_delay=timedelta(minutes=5),
    )

    fetch_wto() >> ingest_wto() >> dbt_build
    fetch_eurostat() >> ingest_eurostat() >> dbt_build


geip_refresh()
